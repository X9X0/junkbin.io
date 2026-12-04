"""
Import board BOM bundles (one JSON file per board) as a Product with its
components, factory-approved alternates and generic passives.

    manage.py import_board_bom PATH [PATH ...] [--dry-run] [--user NAME] [--skip-components]

PATH is a bundle.json or a directory searched recursively for them. Bundle:

    {
      "bundle_version": 1,
      "source_tag": "norway-bom:<board key>",       # marks everything this import owns
      "source_note": "Factory BOM ... file 12345",
      "product": {"manufacturer", "model_number", "revision", "category",
                  "subcategory", "year_manufactured", "description"},
      "components": [{
          "part_number", "manufacturer", "component_type", "package_type",
          "description", "specifications": {}, "reference_designators": ["U1", ...],
          "quantity", "notes",
          "unconfirmed": "why",                       # optional: a part number read from the line that
                                                       # isn't confirmed - the row is marked for review
          "alternates":  [{"part_number", "manufacturer", "description"}],   # factory-approved second
                                                       # sources; description = the alternate's own BOM line
          "equivalents": [{"part_number", "manufacturer", "component_type",
                           "package_type", "description", "specifications"}]
      }]
    }

Optional "firmware": [{"file", "md5", "title", "description", "version",
"chip_architecture", "source_notes"}] - flash dumps, stored unmodified as the
product's Firmware (unapproved, source type "dumped").

Optional "documents": [{"file": "docs/x.zip" (relative to the bundle), "md5",
"schematic_type", "title", "description", "source_notes", "source_type", "source_url"}]
become Schematic records on the product (unapproved; source type leaked unless the
document gives one, e.g. "official" for a maker's own drawings). A file whose md5 is
already on the product is not uploaded again; documents this import added
earlier that are no longer in the bundle are removed.

With "library": true, the bundle has no product: its "product" gives only the "manufacturer", and
its documents go into that brand's library (Schematic rows without a product, brand set) under the
bundle's tag - a maker's bulletins, training guides and drawings that name no single model.

With "attach_to_existing": true, a bundle whose product already exists under
another owner adds its documents to that product and changes nothing else.
With "add_components_to_existing": true, such a bundle adds its components to
that product under the bundle's own tag (a parts list read from documents
another import uploaded) and leaves the product's identity and documents alone.

Generic passives come through as ordinary components (manufacturer "Generic",
part_number a spec string such as "RES 10K 1% 1/10W 0603") whose
"equivalents" are verified current parts.

A row whose entry is "unconfirmed" is shown with the site's REVIEW mark (needs_review)
and its notes say why; its part is an item of the norway-bom-pn review batch. A part
a reviewer marked correct is imported without the mark.

Products and BOM rows carry the bundle's source tag in import_source (never
shown on the site). Re-running is safe: a product this command created is found by its source tag
(so a corrected revision or description updates it in place) and its imported
components replaced; a product that already exists without this
bundle's source tag (somebody else's work) is left alone. New products are
created unapproved. Existing components are reused, never edited - except that ratings
and a package they lack are filled in from the BOM line (apps.components.spec_fill).
A new component's description is its own BOM line without the factory's markers and
MAKER/PART echo; its ratings (value, voltage, power, current, tolerance, ...), package
and type are read from that line and checked against its part number.
"""
import json
import re
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files import File
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Count, OuterRef, Subquery
from django.db.models.functions import Coalesce
from django.utils.text import slugify

from apps.components.makers import canonical_part, canonical_product_maker
from apps.components.models import Component, ProductComponent
from apps.components.mounting import mount_default
from apps.components.spec_fill import fill, plan
from apps.components.spec_parse import clean_bom_text, ic_package
from apps.products.import_review import UNCONFIRMED      # a row's note: part number not confirmed
from apps.products.import_text import bom_component_type, clean_text, clean_title
from apps.products.stub_names import Resolver
from apps.products.models import Firmware, ImportReview, Product, ProductImage, ProductLink, Schematic

PASSIVE_TYPES = ('resistor', 'capacitor', 'inductor', 'ferrite', 'crystal', 'thermistor', 'fuse')
REFDES_MAX = ProductComponent._meta.get_field('reference_designator').max_length or 100_000


PACKAGE = r'(?:PLCC|SOT|SOD|SOP|SSOP|TSSOP|QFN|DFN|QFP|LQFP|TQFP|BGA|DPAK|D2PAK|TO|SOIC|SO|DIP|SMA|SMB|SMC)-?\d*[A-Z]?'


def alternate_description(primary):
    """'Factory-approved alternate to SST 39VF512-90-4C-NH (eeprom, PLCC32)'."""
    import re
    line = primary.get('description', '').split(';')[0].upper()
    package = re.search(rf'(?<![A-Z0-9])({PACKAGE})(?![A-Z])', line)
    hint = ', '.join(x for x in (primary.get('component_type', '').replace('_', ' '),
                                  package.group(1) if package else '') if x and x != 'other')
    text = f"Factory-approved alternate to {primary['manufacturer']} {primary['part_number']}"
    return f'{text} ({hint})' if hint else text


def retitle(obj, title, description):
    """An imported document or firmware file this bundle added earlier: its title and
    description as the bundle now gives them (translations improve)."""
    changed = [f for f, v in (('title', title), ('description', description)) if getattr(obj, f) != v]
    for f in changed:
        setattr(obj, f, title if f == 'title' else description)
    if changed:
        obj.save(update_fields=changed)


def accepted_parts(component_ids):
    """The ids among component_ids whose unconfirmed reading a reviewer marked correct (import review)."""
    if not component_ids:
        return set()
    return set(ImportReview.objects.filter(batch='norway-bom-pn', item_type='bom-part', object_id__in=component_ids,
                                           verdict=ImportReview.Verdict.CORRECT).values_list('object_id', flat=True))


def refresh_usage_counts(component_ids):
    """usage_count (rows on products) recounted for these components in one statement, touching
    only the rows whose count changed: the column is indexed, so each row written costs a
    GIN-index update as well."""
    if not component_ids:
        return
    live = Coalesce(Subquery(ProductComponent.objects.filter(component=OuterRef('pk')).order_by()
                             .values('component').annotate(n=Count('pk')).values('n')), 0)
    Component.objects.filter(pk__in=component_ids).exclude(usage_count=live).update(usage_count=live)


def full_description(bundle):
    """The product description plus where the data came from (shown on the product page)."""
    return clean_text(f"{bundle['product'].get('description', '')} {bundle.get('source_note', '')}".strip())


def refdes_chunks(refdes, limit=REFDES_MAX):
    """Split a refdes list into ', '-joined strings that fit the column."""
    chunk = []
    for ref in refdes:
        if chunk and len(', '.join(chunk + [ref])) > limit:
            yield chunk
            chunk = []
        chunk.append(ref)
    if chunk:
        yield chunk


class Command(BaseCommand):
    help = 'Import board BOM bundles (products, components, alternates, generic passives)'

    def add_arguments(self, parser):
        parser.add_argument('paths', nargs='+')
        parser.add_argument('--dry-run', action='store_true', help='Report, then roll back')
        parser.add_argument('--user', help='Username recorded as creator (default: first superuser)')
        parser.add_argument('--skip-components', '--documents-only', dest='skip_components',
                            action='store_true',
                            help='On products this import already created, update the product fields '
                                 '(revision, description, ...) and documents; leave components alone')

    def handle(self, *args, **options):
        type(self)._resolver = None                      # a fresh view of the site's names for this run
        files = []
        for p in map(Path, options['paths']):
            files += sorted(p.rglob('bundle.json')) if p.is_dir() else [p]
        if not files:
            raise CommandError('no bundle.json found')

        User = get_user_model()
        if options['user']:
            user = User.objects.filter(username=options['user']).first()
            if not user:
                raise CommandError(f"no user {options['user']}")
        else:
            user = User.objects.filter(is_superuser=True).order_by('date_joined').first()

        totals = {'products_created': 0, 'products_updated': 0, 'products_skipped': 0,
                  'components_created': 0, 'placements': 0, 'cross_refs': 0}
        for path in files:
            bundle = json.loads(path.read_text(encoding='utf-8'))
            bundle['product']['manufacturer'] = canonical_product_maker(bundle['product']['manufacturer'])
            if bundle.get('bundle_version') != 1:
                raise CommandError(f'{path}: unsupported bundle_version {bundle.get("bundle_version")}')
            try:
                with transaction.atomic():
                    if options['skip_components']:
                        result = self.sync_documents_only(bundle, user, path.parent, options['dry_run'])
                    else:
                        result = self.import_bundle(bundle, user, path.parent, options['dry_run'])
                    if options['dry_run']:
                        raise _Rollback(result)
            except _Rollback as rb:
                result = rb.result
            for k, v in result.items():
                totals[k] = totals.get(k, 0) + v
            self.stdout.write(f"{path.parent.name}: {_fmt(result)}")
        prefix = 'DRY RUN (rolled back) - ' if options['dry_run'] else ''
        self.stdout.write(self.style.SUCCESS(f'{prefix}{len(files)} bundles: {_fmt(totals)}'))

    def import_bundle(self, bundle, user, folder, dry_run=False):
        tag = bundle['source_tag']
        p = bundle['product']
        result = {'products_created': 0, 'products_updated': 0, 'products_skipped': 0,
                  'components_created': 0, 'placements': 0, 'cross_refs': 0,
                  'documents_added': 0, 'documents_kept': 0, 'documents_removed': 0}
        if bundle.get('library'):
            # a maker's literature that names no one product (a bulletin for a whole line, a training guide):
            # documents under the brand alone, no product made or touched
            result['libraries'] = 1
            self.import_documents(bundle, None, user, folder, dry_run, result, brand=p['manufacturer'])
            return result
        product = self.find_product(bundle)
        if product is None:
            existing = self.existing_product(bundle)
            if bundle.get('attach_to_existing') and existing:
                # somebody else's product (or another import's): add documents, touch nothing else
                result['products_attached'] = 1
                self.import_documents(bundle, existing, user, folder, dry_run, result)
                self.import_firmware(bundle, existing, user, folder, dry_run, result)
                return result
            if bundle.get('add_components_to_existing') and existing:
                # another import's product: this bundle's parts list goes on it under this tag
                # (re-running replaces the rows this tag owns); identity and documents stay theirs
                product = existing
                replaced = self.replace_rows(product, tag)
                result['products_attached'] = 1
            else:
                result['products_skipped'] = 1
                return result
        elif product:
            self.update_identity(product, {**p, 'description': full_description(bundle)})
            replaced = self.replace_rows(product, tag)
            result['products_updated'] = 1
        else:
            product = Product.objects.create(
                manufacturer=p['manufacturer'], model_number=p['model_number'],
                revision=p.get('revision', ''), region='global',
                category=p['category'], subcategory=p.get('subcategory', ''),
                year_manufactured=p.get('year_manufactured'), part_number=p.get('part_number', ''),
                description=full_description(bundle), import_source=tag,
                created_by=user, is_approved=False,
            )
            result['products_created'] = 1
            replaced = set()

        rows = []
        for c in bundle['components']:
            component, created = self.get_component(c, user, tag)
            result['components_created'] += created
            for ref in c.get('alternates', []) + c.get('equivalents', []):
                if 'component_type' in ref and c['manufacturer'] == 'Generic':
                    # a current part suggested for a generic line - not something the factory approved
                    spec = {'specifications': {}, **ref,
                            'description': ref.get('description') or f"Current equivalent of Generic {c['part_number']}"}
                elif ref.get('description'):                # a full record, or an alternate with its own BOM line
                    spec = {'component_type': '', 'specifications': {}, **ref}
                else:                                       # older bundles: describe it as a second source
                    spec = {**c, **ref, 'specifications': {},   # (the BOM line names the primary part)
                            'description': alternate_description(c)}
                other, created = self.get_component(spec, user)
                result['components_created'] += created
                if other.pk != component.pk and not component.cross_references.filter(pk=other.pk).exists():
                    component.cross_references.add(other)
                    result['cross_refs'] += 1
            refs = c.get('reference_designators') or []
            chunks = list(refdes_chunks(refs)) or [[]]
            notes = clean_text(c.get('notes', ''))
            if c.get('unconfirmed'):
                notes = f"{notes}; {UNCONFIRMED}: {clean_text(c['unconfirmed'])}".lstrip('; ')
            for chunk in chunks:
                rows.append(ProductComponent(
                    product=product, component=component,
                    reference_designator=', '.join(chunk),
                    quantity=len(chunk) if chunk else c.get('quantity') or 1,
                    notes=notes, import_source=tag,
                    needs_review=bool(c.get('unconfirmed')),
                    submission_level=ProductComponent.SubmissionLevel.ADVANCED,
                    created_by=user,
                ))

        # an unconfirmed reading a reviewer already marked correct needs no second look
        accepted = accepted_parts({r.component_id for r in rows if r.needs_review})
        for row in rows:
            if row.needs_review and row.component_id in accepted:
                row.needs_review = False
        # one INSERT per batch: ProductComponent.save() would recount the product and the
        # component on every row (a slow update of an indexed column); counted once below
        ProductComponent.objects.bulk_create(rows, batch_size=500)
        result['placements'] = len(rows)
        if any(r.needs_review for r in rows):
            result['unconfirmed'] = sum(1 for r in rows if r.needs_review)

        product.update_component_count()
        refresh_usage_counts(replaced | {r.component_id for r in rows})
        self.import_documents(bundle, product, user, folder, dry_run, result)
        self.import_images(bundle, product, user, folder, dry_run, result)
        self.import_firmware(bundle, product, user, folder, dry_run, result)
        self.import_links(bundle, product, user, dry_run, result)
        return result

    @staticmethod
    def replace_rows(product, tag):
        """Drop the rows this tag put on the product before (a re-run replaces them); the ids of
        the components they named, so their usage counts can be recounted too."""
        old = product.product_components.filter(import_source=tag)
        ids = set(old.values_list('component_id', flat=True))
        old.delete()
        return ids

    @staticmethod
    def find_product(bundle):
        """This import's product (found by source tag, so a corrected revision updates it
        in place), False when there is none yet, None when the name belongs to a product
        somebody else created - which is never touched."""
        p = bundle['product']
        tagged = Product.objects.filter(import_source=bundle['source_tag']).first()
        same_name = Product.objects.filter(
            manufacturer__iexact=p['manufacturer'], model_number__iexact=p['model_number'],
            revision__iexact=p.get('revision', ''), region='global').first()
        if same_name and same_name != tagged:
            return None
        return tagged or False

    @staticmethod
    def existing_product(bundle):
        p = bundle['product']
        return Product.objects.filter(
            manufacturer__iexact=p['manufacturer'], model_number__iexact=p['model_number'],
            revision__iexact=p.get('revision', ''), region='global').first()

    @staticmethod
    def update_identity(product, p):
        fields = {'manufacturer': p['manufacturer'], 'model_number': p['model_number'],
                  'revision': p.get('revision', ''), 'description': p.get('description', ''),
                  'year_manufactured': p.get('year_manufactured'), 'category': p['category'],
                  'subcategory': p.get('subcategory', '')}
        if 'part_number' in p:                      # the maker's order number (Lenovo FRU); absent = leave as is
            fields['part_number'] = p['part_number'] or ''
        if product.category_locked:                 # a moderator re-filed it
            del fields['category'], fields['subcategory']
        changed = [k for k, v in fields.items() if getattr(product, k) != v]
        old_name = slugify(f'{product.manufacturer}-{product.model_number}-{product.revision}')
        for k in changed:
            setattr(product, k, fields[k])
        if changed and slugify(f'{product.manufacturer}-{product.model_number}-{product.revision}') != old_name:
            product.slug = ''           # known by another name now ('ASUS' -> 'Asus' keeps its slug)
            product.save()
        elif changed:
            product.save(update_fields=changed)

    def sync_documents_only(self, bundle, user, folder, dry_run):
        result = {'products_skipped': 0, 'documents_added': 0, 'documents_kept': 0, 'documents_removed': 0}
        product = self.find_product(bundle)
        if not product:
            result['products_skipped'] = 1
            return result
        self.update_identity(product, {**bundle['product'], 'description': full_description(bundle)})
        self.import_documents(bundle, product, user, folder, dry_run, result)
        self.import_images(bundle, product, user, folder, dry_run, result)
        self.import_firmware(bundle, product, user, folder, dry_run, result)
        self.import_links(bundle, product, user, dry_run, result)
        return result

    @staticmethod
    def import_images(bundle, product, user, folder, dry_run, result):
        """Bundle "images" (e.g. a document's first page as a cover): added once, unapproved,
        preview image only when the product has no picture yet."""
        for img in bundle.get('images', []):
            caption = clean_title(img['caption'])[:200]
            same = product.images.filter(caption__in=[caption, img['caption'][:200]])
            if same.exists():
                same.exclude(caption=caption).update(caption=caption)     # added before captions were cleaned
                continue
            result['images_added'] = result.get('images_added', 0) + 1
            if dry_run:
                continue
            path = folder / img['file']
            if not path.is_file():
                raise CommandError(f'{path}: image missing')
            with path.open('rb') as fh:
                ProductImage.objects.create(
                    product=product, image=File(fh, name=f'{product.pk}-cover.jpg'),
                    image_type=img.get('image_type') or ProductImage.ImageType.OTHER,
                    caption=caption, is_primary=not product.images.exists(),
                    uploaded_by=user, is_approved=False)

    @staticmethod
    def import_firmware(bundle, product, user, folder, dry_run, result):
        """Bundle "firmware" (flash dumps, imported unmodified): added once per md5, unapproved;
        files this import added earlier that the bundle no longer lists are removed."""
        tag = bundle['source_tag']
        wanted = {f['md5'] for f in bundle.get('firmware', [])}
        have = {}
        for fw in product.firmware_files.all():
            marker = fw.source_notes.rsplit('md5:', 1)
            if len(marker) == 2:
                have[marker[1].strip()] = fw
        for md5, fw in have.items():
            if fw.source_notes.startswith(f'[{tag}]') and md5 not in wanted:
                if not dry_run:
                    fw.file.delete(save=False)
                    fw.delete()
                result['firmware_removed'] = result.get('firmware_removed', 0) + 1
        for item in bundle.get('firmware', []):
            if item['md5'] in have:
                result['firmware_kept'] = result.get('firmware_kept', 0) + 1
                fw = have[item['md5']]
                if fw.source_notes.startswith(f'[{tag}]') and not dry_run:     # ours: keep its text current
                    retitle(fw, clean_title(item['title'])[:300], clean_text(item.get('description', '')))
                continue
            path = folder / item['file']
            if not path.is_file():
                raise CommandError(f'{path}: firmware file missing')
            result['firmware_added'] = result.get('firmware_added', 0) + 1
            if dry_run:
                continue
            with path.open('rb') as fh:
                Firmware.objects.create(
                    product=product, file=File(fh, name=path.name),
                    title=clean_title(item['title'])[:300], description=clean_text(item.get('description', '')),
                    version=item.get('version', '')[:50], chip_architecture=item.get('chip_architecture', '')[:100],
                    source_type=Firmware.SourceType.DUMPED,
                    source_notes=f"[{tag}] {item.get('source_notes', '')} md5:{item['md5']}",
                    uploaded_by=user, is_approved=False,
                )

    FAMILIES = ('THINKPAD', 'IDEAPAD', 'LEGION', 'YOGA', 'THINKBOOK', 'INSPIRON', 'LATITUDE', 'VOSTRO', 'PRECISION', 'XPS',
                'PAVILION', 'ENVY', 'ELITEBOOK', 'PROBOOK', 'ZBOOK', 'OMEN', 'SPECTRE', 'COMPAQ', 'PRESARIO', 'ASPIRE',
                'TRAVELMATE', 'EXTENSA', 'NITRO', 'PREDATOR', 'SWIFT', 'SATELLITE', 'TECRA', 'PORTEGE', 'QOSMIO', 'VAIO',
                'VIVOBOOK', 'ZENBOOK', 'ROG', 'TUF', 'LIFEBOOK', 'AMILO', 'IDEACENTRE', 'THINKCENTRE', 'ONE', 'PRO', 'SLIM',
                'GAMING', 'EDGE', 'ESSENTIAL', 'NOTEBOOK', 'LAPTOP', 'SERIES', 'STUDIO', 'MINI')

    @classmethod
    def host_products(cls, name, exclude_tag_prefix='norway-board:'):
        """The products a retail name ('Lenovo ThinkPad T440', 'Dell Inspiron 15 7567', 'Acer Aspire E1-431 E1-471')
        names exactly: brand = the product's manufacturer; the rest, with or without the family word, or each
        model token of a multi-model name, must equal the product's model number once spaces, dashes and
        case are dropped. No substring matching: 'HP G4' alone matches nothing."""
        words = name.split()
        if len(words) < 2:
            return []
        brand, rest = words[0], words[1:]
        if rest and rest[0].upper() in cls.FAMILIES and len(rest) == 1:
            return []
        norm = lambda s: re.sub(r'[^a-z0-9]', '', s.lower())
        forms = {norm(' '.join(rest))}
        family = rest[0] if rest[0].upper() in cls.FAMILIES else None
        body = rest[1:] if family else rest
        if family and body:
            forms.add(norm(' '.join(body)))
        tokens = [t for t in body if re.search(r'\d', t) and not re.fullmatch(r'\d{1,2}"?|G\d{1,2}|GEN\s?\d{1,2}', t, re.I)]   # not '15' (inches), not 'G1' (HP generation)
        if len(tokens) > 1:                                 # 'E1-431 E1-471': each is a model
            for t in tokens:
                forms.add(norm(t))
                if family:
                    forms.add(norm(f'{family} {t}'))
        forms.discard('')
        if not forms:
            return []
        hosts = Product.objects.filter(manufacturer__iexact=brand)
        if exclude_tag_prefix:
            hosts = hosts.exclude(import_source__startswith=exclude_tag_prefix)
        # Apple names a machine by its A-number alone ('Apple A1398'); the site's product is 'MacBook Pro A1398'
        a_number = body[0].lower() if brand.lower() == 'apple' and len(body) == 1 and re.fullmatch(r'A\d{4}', body[0], re.I) else None
        found = [p for p in hosts.only('id', 'model_number', 'import_source')
                 if norm(p.model_number) in forms or (a_number and norm(p.model_number).endswith(a_number))]
        if not found and len(tokens) <= 1:
            # the same machine under another spelling ('Dell Inspirion 15-3567' -> the site's 'Dell 15-3567'): see stub_names
            one = cls.resolver().find(brand, ' '.join(rest), exclude_tag_prefix=exclude_tag_prefix)
            if one is not None:
                found = [one]
        return found

    _resolver = None

    @classmethod
    def resolver(cls):
        if cls._resolver is None:
            cls._resolver = Resolver()
        return cls._resolver

    def import_links(self, bundle, product, user, dry_run, result):
        """bundle['links']: [{'host': 'Lenovo ThinkPad T440', 'kind': 'fitted_in', 'evidence': '...'}] - the devices
        this board is fitted in, by retail name. Each name that is exactly a product on the site becomes a
        ProductLink (unapproved, tagged); links under this tag that the bundle no longer names are removed."""
        if 'links' not in bundle:
            return
        tag = bundle['source_tag'].replace('norway-board:', 'norway-board-links:', 1)
        wanted = {}

        def hosts_of(link):                              # a 'part_of' host is itself a board of this lane
            kind = link.get('kind', ProductLink.Kind.FITTED_IN)
            return self.host_products(link['host'], exclude_tag_prefix=None if kind == ProductLink.Kind.PART_OF else 'norway-board:')

        unresolved = 0
        for link in bundle['links']:
            kind = link.get('kind', ProductLink.Kind.FITTED_IN)
            if kind not in ProductLink.Kind.values:
                raise CommandError(f"unknown link kind {kind!r}")
            hosts = hosts_of(link)
            if not hosts and link.get('stub') and kind == ProductLink.Kind.FITTED_IN:
                stub = self.stub_machine(bundle, product, link, user, dry_run, result)
                hosts = [stub] if stub else []
            if not hosts and not (dry_run and link.get('_would_stub')):
                unresolved += 1
            for host in hosts:
                if host.pk != product.pk:
                    wanted.setdefault((host.pk, kind), (host, link.get('evidence', '')[:1000]))
        result['links_unresolved'] = result.get('links_unresolved', 0) + unresolved
        ours = {(l.host_id, l.kind): l for l in ProductLink.objects.filter(part=product, import_source=tag)}
        for key, l in ours.items():
            if key not in wanted:
                result['links_removed'] = result.get('links_removed', 0) + 1
                if not dry_run:
                    l.delete()
        for key, (host, evidence) in wanted.items():
            if key in ours:
                result['links_kept'] = result.get('links_kept', 0) + 1
                if not dry_run and ours[key].evidence != evidence:
                    ours[key].evidence = evidence
                    ours[key].save(update_fields=['evidence'])
                continue
            if ProductLink.objects.filter(part=product, host=host, kind=key[1]).exists():
                result['links_kept'] = result.get('links_kept', 0) + 1       # somebody else's link, same fact
                continue
            result['links_added'] = result.get('links_added', 0) + 1
            if not dry_run:
                ProductLink.objects.create(part=product, host=host, kind=key[1], evidence=evidence,
                                           import_source=tag, created_by=user, is_approved=False)

    STUB_TAG = 'norway-machine'

    @classmethod
    def stub_machine(cls, bundle, board, link, user, dry_run, result):
        """A machine the lane names (link['host'] = 'HP Pavilion x2 12-b') that is not a product yet becomes one, so the
        board has a host page to link to and later lanes (manuals, firmware, photos) attach to the same product.
        Only when the bundle vouches for the name (link['stub'] = {'category', 'source'}: the collection's own
        filename, or two or more parts listings), the brand already exists on the site and the model carries a
        digit. Unapproved, tagged norway-machine:<board folder>, in the norway-machine review batch."""
        stub = link['stub']
        bp = bundle['product']
        return cls.make_stub(
            link['host'], stub.get('category') or bp.get('category') or 'laptop',
            tag=f"{cls.STUB_TAG}:{bundle['source_tag'].split(':', 1)[1]}",
            describe=lambda brand, model: (
                f"{brand} {model}: known from the {bp['manufacturer']} {bp['model_number']} schematic in the "
                f"letus.repair collection, which names this machine ({stub.get('source', 'in its filename')}). "
                f"It uses the {bp['manufacturer']} {bp['model_number']} {bp.get('subcategory', 'mainboard').lower()}. "
                f"No manual, firmware or photos yet."),
            user=user, dry_run=dry_run, result=result, link=link)

    @classmethod
    def make_stub(cls, name, category, tag, describe, user, dry_run, result, link=None):
        """The product for a machine name, created as a stub when the site lacks it: None when the name cannot be
        trusted (one word, no digit, unknown brand, a family word alone), the existing product when the cleaned
        name is one, else a new unapproved product tagged `tag`."""
        words = name.split()
        if len(words) < 2 or not re.search(r'\d', ' '.join(words[1:])):
            return None
        brand = Product.objects.filter(manufacturer__iexact=words[0]).exclude(import_source__startswith=f'{cls.STUB_TAG}:') \
            .values_list('manufacturer', flat=True).first()
        if not brand:
            return None                                     # a brand the site has never seen is not worth a stub
        model = cls.stub_model(words[1:])
        if not model:
            return None
        existing = Product.objects.filter(manufacturer__iexact=brand, model_number__iexact=model).first()
        if existing:
            return existing                                 # 'Dell Inspiron 15 7567' cleaned is the Dell Inspiron 7567 the site has
        cleaned = cls.resolver().clean(brand, model)        # one spelling per machine: see stub_names
        if cleaned is None:
            return None
        existing = cls.resolver().find(brand, cleaned, category=category)
        if existing is None and cleaned.name.lower() != model.lower():
            existing = Product.objects.filter(manufacturer__iexact=brand, model_number__iexact=cleaned.name).first()
        if existing is not None:
            return existing                                 # 'Dell Inspirion 15-3567' is the site's 'Dell 15-3567'
        model = cleaned.name
        result['machines_created'] = result.get('machines_created', 0) + 1
        if dry_run:
            if link is not None:
                link['_would_stub'] = True
            return None
        stub = Product.objects.create(manufacturer=brand, model_number=model, category=category,
                                      description=describe(brand, model), import_source=tag,
                                      created_by=user, is_approved=False)
        cls.resolver().remember(stub)
        return stub

    NOT_MODEL = re.compile(r'^(?:GT\d{3}M?X?|GTX\d{3,4}|MX\d{3}|RTX\d{4}|HM\d{2,3}|QM\d{2,3}|PM\d{2,3}|UM\d{2,3}|HD\d{4}|\d+GB|\d+TB|'
                           r'I[3579]|\d{1,2}(?:\.\d)?"?|GEN\s?\d|G\d{1,2}|[A-Z]{2}\d{2}[A-Z]?\d{2,3}[A-Z]{0,2}|N\d{2}[A-Z]-[A-Z]{2}|'
                           r'DA0?[0-9A-Z]{2,4}(?:MB|LB|DB)[0-9A-Z]{2,4}|L[AS]-?[A-Z0-9]{4,5}P?|N[MS]-?[A-Z]\d{3,4}|6050A\d{7}(?:-[A-Z0-9]+)*|'
                           r'BA41-\d{5}[A-Z]?|820-\d{4,5}(?:-[A-Z0-9]+)?|\d{5}-[A-Z0-9]{1,3})$', re.I)   # ODM board codes are not models

    SUFFIX_WORDS = {'PLUS', 'PRO', 'MAX', 'MINI', 'AIR', 'ULTRA', 'LITE', 'SE', 'XL', 'DUO', 'SLIM', 'TOUCH', 'EDGE', 'NOTE', 'FE',
                    'NEO', 'PRIME', 'ACTIVE'}

    @classmethod
    def stub_model(cls, words):
        """The model a stub gets from a listing name: the family words and the model tokens that follow; GPU,
        chipset, memory and generation tokens ('GT540M HM65', '8GB', 'G6') are skipped, and a token shaped like a
        model already taken ('Satellite P750 P755', 'E1-431 E1-471') names another machine, so the name stops there."""
        family, models, shapes = [], [], set()
        words = [t for w in words for t in w.split('/') if t]                  # 'E1-572/E1-570' lists two models
        for w in words:
            if re.search(r'\d', w):
                if cls.NOT_MODEL.match(w) and not (re.fullmatch(r'\d{1,2}(?:\.\d)?[A-Z]?', w, re.I)
                                                   and any(f.lower() in ('iphone', 'ipad', 'galaxy', 'pixel', 'surface') for f in family)):
                    continue                               # 'iPhone 7 Plus': the 7 is the model
                shape = re.sub(r'\d', '9', w.upper())
                if shape in shapes:
                    break                                  # a sibling model: another machine
                if models and re.fullmatch(r'[A-Z0-9]{4,5}', w) and sum(c.isalpha() for c in w) >= 2:
                    break                                  # an ODM project code after the model (Z485 LZ2B)
                models.append(w)
                shapes.add(shape)
            elif not models:
                family.append(w)
            elif w.upper() in cls.SUFFIX_WORDS:
                models.append(w)                           # 'iPhone 7 Plus', 'Galaxy S7 Edge'
            else:
                break                                      # words after the model (chipset names, 'Laptop')
        if not models or (not family and len(re.sub(r'[^A-Za-z0-9]', '', ''.join(models))) < 3):
            return None
        return ' '.join([*family, *models])[:100]

    @staticmethod
    def import_documents(bundle, product, user, folder, dry_run, result, brand=None):
        """The bundle's documents on the product - or, with no product, in the brand's library (Schematic rows
        with product None and the brand set)."""
        tag = bundle['source_tag']
        wanted = {d['md5'] for d in bundle.get('documents', [])}
        owned = product.schematics.all() if product else Schematic.objects.filter(product__isnull=True, brand=brand)
        ours = owned.filter(source_notes__startswith=f'[{tag}]')
        have = {}
        for sch in owned:
            marker = sch.source_notes.rsplit('md5:', 1)
            if len(marker) == 2:
                have[marker[1].strip()] = sch
        for sch in ours:
            md5 = sch.source_notes.rsplit('md5:', 1)[-1].strip()
            if md5 not in wanted:
                if not dry_run:
                    sch.file.delete(save=False)
                    sch.delete()
                result['documents_removed'] += 1
        for doc in bundle.get('documents', []):
            if doc['md5'] in have:
                result['documents_kept'] += 1
                sch = have[doc['md5']]
                if sch and not dry_run and sch.source_notes.startswith(f'[{tag}]'):   # ours: keep its text current
                    retitle(sch, clean_title(doc['title'])[:300], clean_text(doc.get('description', '')))
                continue
            path = folder / doc['file']
            if not path.is_file():
                raise CommandError(f'{path}: document missing')
            if doc.get('source_type') and doc['source_type'] not in Schematic.SourceType.values:
                raise CommandError(f"{path}: unknown source_type {doc['source_type']!r}")
            result['documents_added'] += 1
            if dry_run:
                have[doc['md5']] = None
                continue            # nothing written to storage on a dry run
            with path.open('rb') as fh:
                have[doc['md5']] = Schematic.objects.create(      # a file listed twice is added once
                    product=product, brand=brand or product.manufacturer, file=File(fh, name=path.name),
                    schematic_type=doc.get('schematic_type') or Schematic.SchematicType.OTHER,
                    title=clean_title(doc['title'])[:300], description=clean_text(doc.get('description', '')),
                    version=product.revision if product else '',
                    source_type=doc.get('source_type') or Schematic.SourceType.LEAKED,
                    source_url=doc.get('source_url', ''),
                    source_notes=f"[{tag}] {doc.get('source_notes', '')} md5:{doc['md5']}",
                    uploaded_by=user, is_approved=False,
                )

    @staticmethod
    def get_component(c, user, tag=''):
        """The component for a bundle entry. A new one gets its ratings, package and type from its
        own BOM line; an existing one is never edited, except that ratings and a package it lacks
        are filled in from the line. A new part whose line names no package gets the mounting its
        board implies (mounting.mount_default: 'SMD' on a mainboard, 'Axial' in an amplifier)."""
        line = c.get('description', '')
        own_line = (c.get('manufacturer') != 'Generic'          # these describe another part's line:
                    and not line.startswith(('Factory-approved alternate', 'Current equivalent')))
        maker, part = canonical_part(c['manufacturer'], c['part_number'])      # 'YAGEO' -> 'Yageo'
        component = Component.objects.filter(manufacturer__iexact=maker, part_number__iexact=part).first()
        if component:
            if own_line:
                fill(component, line)
            return component, 0
        component = Component(
            manufacturer=maker, part_number=part,
            component_type=(bom_component_type(line)
                            if c.get('component_type') in (None, '', 'ic', 'other') and c.get('manufacturer') != 'Generic'
                            else None) or c.get('component_type') or 'other',
            package_type=c.get('package_type', '')[:50],
            description=clean_bom_text(clean_text(line)) if own_line else clean_text(line),
            specifications=c.get('specifications') or {},
            created_by=user,
        )
        if own_line:
            planned = plan(component, line)
            component.specifications, component.package_type = planned['specs'], planned['package']
            if planned['type'] and component.manufacturer != 'Generic':
                component.component_type = planned['type']
            elif not component.package_type and component.component_type not in PASSIVE_TYPES:
                component.package_type = ic_package(line) or ''
        if not component.package_type:
            component.package_type = mount_default(tag, component.component_type, component.specifications)
        component.save()
        return component, 1


class _Rollback(Exception):
    def __init__(self, result):
        self.result = result


def _fmt(d):
    return ', '.join(f'{k.replace("_", " ")} {v}' for k, v in d.items() if v)

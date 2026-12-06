"""
What a moderator's rejection of an imported row leaves behind (ImportRejection), and how the nightly content
publish (load_content) recognises the same thing coming back from dev.

Rejecting deletes the row. Dev still has its copy (content flows dev -> prod every night and dev's copy is only
replaced by prod's at 03:00, after the lanes have re-created it), so without a record the next publish would add it
again. The record names the row by id and by what it was, so a lane that re-creates the same thing under a new id is
caught too: a product by maker, model, revision and region; a file by its md5 at the same place (the product, or the
brand library), since the same manual relabelled for the right product is a different thing and welcome. Reasons that
condemn the file itself ('Unreadable', 'Rights', a corrupt or personal-data firmware dump) block the md5 anywhere.
"""
import hashlib

FILE_REASONS = {'Unreadable', 'Rights', 'Corrupt or empty', 'Personal data'}


def md5_of_file(field):
    """md5 of a FileField's content, '' when the file is not there."""
    try:
        h = hashlib.md5()
        with field.open('rb') as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b''):
                h.update(chunk)
        return h.hexdigest()
    except (OSError, ValueError):
        return ''


def rejection_key(item_type, obj, md5=''):
    """The row's identity beyond its id: 'product:acer|aspire e1-521||global',
    'schematic:<md5>|<product id>' or 'schematic:<md5>|brand:stamford', 'firmware:<md5>|<product id>'."""
    if item_type == 'product':
        return 'product:' + '|'.join(str(x or '') for x in (obj.manufacturer, obj.model_number, obj.revision, obj.region)).lower()
    place = str(obj.product_id) if obj.product_id else 'brand:' + str(getattr(obj, 'brand', '') or '').lower()
    return f'{item_type}:{md5}|{place}'


def record_rejection(item_type, obj, reason, notes, user):
    from .models import ImportRejection
    md5 = '' if item_type == 'product' else md5_of_file(obj.file)
    title = str(obj) if item_type == 'product' else obj.title
    return ImportRejection.objects.create(item_type=item_type, object_id=obj.pk, key=rejection_key(item_type, obj, md5),
                                          md5=md5, title=title[:300], reason=(reason or '')[:50], notes=notes or '',
                                          rejected_by=user if getattr(user, 'pk', None) else None)


class Rejected:
    """The loader's view of the rejections on this site: is this incoming row one of them?"""

    def __init__(self):
        from .models import ImportRejection
        rows = list(ImportRejection.objects.values_list('item_type', 'object_id', 'key', 'md5', 'reason'))
        self.ids = {oid for _, oid, _, _, _ in rows}
        self.keys = {key for _, _, key, _, _ in rows}
        self.md5s = {md5 for _, _, _, md5, reason in rows if md5 and reason in FILE_REASONS}

    def __bool__(self):
        return bool(self.ids or self.keys or self.md5s)

    def product(self, obj):
        return obj.pk in self.ids or rejection_key('product', obj) in self.keys

    def file(self, item_type, obj, md5):
        return obj.pk in self.ids or (md5 and md5 in self.md5s) or rejection_key(item_type, obj, md5) in self.keys

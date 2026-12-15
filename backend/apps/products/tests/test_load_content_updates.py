"""The content publish carries a lane's re-filing to the site that already has the rows: category and subcategory of
an imported product (unless a moderator locked them), the title of an imported document not yet approved."""
import io

import pytest
from django.core.files.base import ContentFile
from django.core.management import call_command

from apps.products.models import Product, Schematic

pytestmark = pytest.mark.django_db


def test_update_rows_carries_category_and_title_changes(tmp_path, settings):
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    alt = Product.objects.create(manufacturer='Stamford', model_number='UC224', category='alternator', subcategory='Alternator',
                                 is_approved=False, import_source='generator-info:Stamford_UC224')
    locked = Product.objects.create(manufacturer='Generac', model_number='H-100', category='industrial', subcategory='Genset controller',
                                    is_approved=True, import_source='generator-info:Generac_H-100')
    person = Product.objects.create(manufacturer='Acme', model_number='X1', category='industrial', subcategory='Thing')
    doc = Schematic.objects.create(product=alt, brand='Stamford', title='UC224 service manual (TD-UC224)', schematic_type='service_manual',
                                   file=ContentFile(b'uc', name='uc.pdf'), source_notes='generator-info.com: Stamford/UC224.pdf')
    approved = Schematic.objects.create(product=alt, brand='Stamford', title='Wiring (W-1)', schematic_type='wiring_diagram',
                                        file=ContentFile(b'w', name='w.pdf'), source_notes='generator-info.com: Stamford/W-1.pdf',
                                        is_approved=True)
    out = tmp_path / 'export'
    call_command('export_content', str(out))
    # the other site still has the lane's earlier filing, a moderator's lock on one product, and the old titles
    Product.objects.filter(pk=alt.pk).update(category='generator', subcategory='Generator set')
    Product.objects.filter(pk=locked.pk).update(category='transfer_switch', subcategory='Automatic transfer switch', category_locked=True)
    Product.objects.filter(pk=person.pk).update(category='generator', subcategory='Generator set')
    Schematic.objects.filter(pk=doc.pk).update(title='TD-UC224')
    Schematic.objects.filter(pk=approved.pk).update(title='W-1')
    buf = io.StringIO()
    call_command('load_content', str(out), '--allow-missing-files', stdout=buf)
    assert Product.objects.get(pk=alt.pk).category == 'generator'                      # without the flag nothing moves
    assert Schematic.objects.get(pk=doc.pk).title == 'TD-UC224'
    buf = io.StringIO()
    call_command('load_content', str(out), '--allow-missing-files', '--update-rows', stdout=buf)
    alt.refresh_from_db()
    assert (alt.category, alt.subcategory) == ('alternator', 'Alternator')
    assert Product.objects.get(pk=locked.pk).category == 'transfer_switch'             # the moderator's lock holds
    assert Product.objects.get(pk=person.pk).category == 'generator'                   # not an import: never touched
    assert Schematic.objects.get(pk=doc.pk).title == 'UC224 service manual (TD-UC224)'
    assert Schematic.objects.get(pk=approved.pk).title == 'W-1'                        # approved: the title stays
    report = buf.getvalue()
    assert 'categories updated: 1' in report and 'titles updated: 1' in report


def test_update_rows_follows_a_merged_product(tmp_path, settings):
    """A lane re-run gives a product a new id on the exporting site; the row here with the same maker and model takes
    the new category."""
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    p = Product.objects.create(manufacturer='Leroy-Somer', model_number='R438', category='industrial', subcategory='Voltage regulator',
                               is_approved=False, import_source='generator-info:Leroy-Somer_R438')
    out = tmp_path / 'export'
    call_command('export_content', str(out))
    p.delete()
    older = Product.objects.create(manufacturer='Leroy-Somer', model_number='R438', category='alternator', subcategory='Alternator',
                                   is_approved=False, import_source='generator-info:Leroy-Somer_R_438')   # the bundle's old name
    other = Product.objects.create(manufacturer='Acme', model_number='Z9', category='generator', subcategory='Generator set',
                                   is_approved=False, import_source='other-lane:Acme_Z9')
    buf = io.StringIO()
    call_command('load_content', str(out), '--allow-missing-files', '--update-rows', stdout=buf)
    older.refresh_from_db()
    assert (older.category, older.subcategory) == ('industrial', 'Voltage regulator')
    assert older.import_source == 'generator-info:Leroy-Somer_R438'      # follows the lane's renamed bundle
    assert 'import tags updated: 1' in buf.getvalue()
    other.refresh_from_db()
    assert other.import_source == 'other-lane:Acme_Z9'                   # another lane's row is not touched
    assert Product.objects.count() == 2


def test_a_document_from_the_same_source_does_not_come_in_twice(tmp_path, settings):
    """A lane re-run gives its product and documents new ids; the product merges by maker and model into the row here,
    and a document already here from the same source URL is skipped rather than added a second time."""
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    p = Product.objects.create(manufacturer='Stamford', model_number='UC224', category='alternator', subcategory='Alternator',
                               is_approved=False, import_source='generator-info:Stamford_UC224')
    Schematic.objects.create(product=p, brand='Stamford', title='UC224-274', schematic_type='service_manual',
                             file=ContentFile(b'uc', name='uc.pdf'), source_url='https://generator-info.com/Stamford/UC224-274.pdf')
    Schematic.objects.create(product=p, brand='Stamford', title='Wiring', schematic_type='wiring_diagram',
                             file=ContentFile(b'w', name='w.pdf'), source_url='https://generator-info.com/Stamford/W-1.pdf')
    out = tmp_path / 'export'
    call_command('export_content', str(out))
    Schematic.objects.all().delete()
    p.delete()
    older = Product.objects.create(manufacturer='Stamford', model_number='UC224', category='alternator', subcategory='Alternator',
                                   is_approved=False, import_source='generator-info:Stamford_UC224')
    Schematic.objects.create(product=older, brand='Stamford', title='UC224-274 (old copy)', schematic_type='service_manual',
                             file=ContentFile(b'uc', name='uc-old.pdf'), source_url='https://generator-info.com/Stamford/UC224-274.pdf')
    buf = io.StringIO()
    call_command('load_content', str(out), '--allow-missing-files', stdout=buf)
    assert Product.objects.count() == 1
    assert sorted(Schematic.objects.values_list('title', flat=True)) == ['UC224-274 (old copy)', 'Wiring']
    assert 'schematics already here (same source): 1' in buf.getvalue()

"""A moderator's rejection of an imported row is kept, and the content publish does not bring the row back."""
import hashlib
import io
import json
import os

import pytest
from django.core.files.base import ContentFile
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.products.models import ImportRejection, Product, Schematic
from apps.products.rejections import Rejected, rejection_key

pytestmark = pytest.mark.django_db


def _moderator(django_user_model):
    return django_user_model.objects.create_user(username='mod', email='mod@example.com', password='x', is_staff=True)


def test_rejecting_an_imported_document_keeps_its_md5_and_place(django_user_model):
    product = Product.objects.create(manufacturer='Stamford', model_number='NAC 160', category='generator', is_approved=True)
    doc = Schematic.objects.create(product=product, brand='Stamford', title='NAC MANUAL', schematic_type='user_manual',
                                   file=ContentFile(b'%PDF-1.4 nac', name='nac.pdf'), is_approved=False)
    client = APIClient()
    client.force_authenticate(_moderator(django_user_model))
    r = client.post(f'/api/schematics/{doc.pk}/reject/', {'notes': 'cover names NAC 160 and 190', 'reason': 'Wrong product'})
    assert r.status_code == 204
    assert not Schematic.objects.filter(pk=doc.pk).exists()
    rej = ImportRejection.objects.get()
    assert rej.item_type == 'schematic' and rej.object_id == doc.pk and rej.reason == 'Wrong product'
    assert rej.md5 == hashlib.md5(b'%PDF-1.4 nac').hexdigest()
    assert rej.key == f'schematic:{rej.md5}|{product.pk}'
    assert rej.notes == 'cover names NAC 160 and 190' and rej.title == 'NAC MANUAL'


def test_rejecting_an_imported_product_keeps_its_name(django_user_model):
    product = Product.objects.create(manufacturer='Olympian', model_number='AUTO 2001', category='generator', is_approved=False)
    client = APIClient()
    client.force_authenticate(_moderator(django_user_model))
    assert client.post(f'/api/products/{product.pk}/reject/', {'reason': 'Missing details'}).status_code == 204
    rej = ImportRejection.objects.get()
    assert rej.key == 'product:olympian|auto 2001||global' and rej.reason == 'Missing details'


def test_the_loader_recognises_a_rejected_row_by_id_name_or_file():
    product = Product.objects.create(manufacturer='Olympian', model_number='AUTO 2001', category='generator')
    doc = Schematic(product=product, brand='Olympian', title='x', file='schematics/x.pdf')
    ImportRejection.objects.create(item_type='product', object_id=product.pk, key=rejection_key('product', product), reason='Spam')
    ImportRejection.objects.create(item_type='schematic', object_id=doc.pk, key=rejection_key('schematic', doc, 'abc'), md5='abc',
                                   reason='Wrong product')
    ImportRejection.objects.create(item_type='schematic', object_id=doc.pk, key=rejection_key('schematic', doc, 'bad'), md5='bad',
                                   reason='Unreadable')
    rejected = Rejected()
    assert rejected.product(product)
    again = Product(manufacturer='olympian', model_number='Auto 2001', category='generator')         # a lane's fresh copy
    assert rejected.product(again)
    assert not rejected.product(Product(manufacturer='Olympian', model_number='AUTO 2002', category='generator'))
    other = Product.objects.create(manufacturer='Stamford', model_number='NAC 190', category='generator')
    assert rejected.file('schematic', Schematic(product=product, file='schematics/y.pdf'), 'abc')     # same file, same place
    assert not rejected.file('schematic', Schematic(product=other, file='schematics/y.pdf'), 'abc')   # relabelled: welcome
    assert rejected.file('schematic', Schematic(product=other, file='schematics/y.pdf'), 'bad')       # unreadable anywhere
    assert not rejected.file('schematic', Schematic(product=other, file='schematics/y.pdf'), 'zzz')


def test_load_content_skips_rejected_rows(tmp_path, settings):
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    keep = Product.objects.create(manufacturer='Stamford', model_number='NAC 190', category='generator', is_approved=False,
                                  import_source='generator-info:Stamford_NAC_190')
    gone = Product.objects.create(manufacturer='Olympian', model_number='AUTO 2001', category='generator', is_approved=False,
                                  import_source='generator-info:Olympian_AUTO_2001')
    doc_keep = Schematic.objects.create(product=keep, brand='Stamford', title='keep', schematic_type='user_manual',
                                        file=ContentFile(b'keep', name='keep.pdf'))
    doc_gone = Schematic.objects.create(product=keep, brand='Stamford', title='gone', schematic_type='user_manual',
                                        file=ContentFile(b'gone', name='gone.pdf'))
    doc_of_gone = Schematic.objects.create(product=gone, brand='Olympian', title='of gone', schematic_type='user_manual',
                                           file=ContentFile(b'ofgone', name='ofgone.pdf'))
    out = tmp_path / 'export'
    call_command('export_content', str(out))
    # the moderator rejects a product and a document; dev still has both
    ImportRejection.objects.create(item_type='product', object_id=gone.pk, key=rejection_key('product', gone), reason='Spam')
    ImportRejection.objects.create(item_type='schematic', object_id=doc_gone.pk, md5=hashlib.md5(b'gone').hexdigest(),
                                   key=rejection_key('schematic', doc_gone, hashlib.md5(b'gone').hexdigest()), reason='Duplicate')
    Schematic.objects.all().delete()
    Product.objects.all().delete()
    buf = io.StringIO()
    call_command('load_content', str(out), '--allow-missing-files', stdout=buf)
    assert set(Product.objects.values_list('model_number', flat=True)) == {'NAC 190'}
    assert set(Schematic.objects.values_list('title', flat=True)) == {'keep'}
    report = buf.getvalue()
    assert 'products skipped (rejected here): 1' in report
    assert 'products.Schematic skipped (rejected here): 1' in report
    assert 'products.Schematic skipped (product rejected here): 1' in report

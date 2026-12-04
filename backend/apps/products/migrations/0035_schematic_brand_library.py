# A document may belong to a brand's library rather than to one product: Schematic.product becomes optional and
# Schematic.brand names the maker (filled from the product for every document that has one).

from django.db import migrations, models
import django.db.models.deletion


def fill_brand(apps, schema_editor):
    Schematic = apps.get_model('products', 'Schematic')
    Product = apps.get_model('products', 'Product')
    for pid, maker in Product.objects.values_list('id', 'manufacturer').iterator(chunk_size=5000):
        Schematic.objects.filter(product_id=pid, brand='').update(brand=maker)


class Migration(migrations.Migration):

    dependencies = [
        ('products', '0034_generator_transfer_switch_engine_categories'),
    ]

    operations = [
        migrations.AlterField(
            model_name='schematic',
            name='product',
            field=models.ForeignKey(
                blank=True,
                help_text="The product this document is for; empty for a document in a brand's library (a bulletin for a whole line, a training guide)",
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name='schematics',
                to='products.product',
            ),
        ),
        migrations.AddField(
            model_name='schematic',
            name='brand',
            field=models.CharField(
                blank=True,
                db_index=True,
                help_text='The maker: filled from the product when there is one, the only owner otherwise',
                max_length=100,
            ),
        ),
        migrations.RunPython(fill_brand, migrations.RunPython.noop),
    ]

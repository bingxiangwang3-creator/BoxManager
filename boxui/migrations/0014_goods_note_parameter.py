from django.db import migrations
from django.db.models import F


def fill_goods_note_from_parameter(apps, schema_editor):
    Goods = apps.get_model('boxui', 'Goods')
    Goods.objects.update(goods_note=F('goods_desc'))


class Migration(migrations.Migration):

    dependencies = [
        ('boxui', '0013_devicebinding'),
    ]

    operations = [
        migrations.RunPython(fill_goods_note_from_parameter, migrations.RunPython.noop),
    ]

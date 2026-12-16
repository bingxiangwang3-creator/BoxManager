from django.db import migrations


def combine_goods_info(desc, name, goods_class, specs, package):
    parts = []
    for value in [desc, goods_class if goods_class != name else '', specs, package]:
        value = str(value or '').strip()
        if value and value not in parts:
            parts.append(value)
    return ' · '.join(parts)


def fill_notes(apps, schema_editor):
    Goods = apps.get_model('boxui', 'Goods')
    for goods in Goods.objects.all().iterator():
        note = combine_goods_info(
            goods.goods_desc,
            goods.goods_name,
            goods.goods_class,
            goods.goods_specs,
            goods.goods_shape,
        )
        if goods.goods_note != note:
            Goods.objects.filter(pk=goods.pk).update(goods_note=note)


class Migration(migrations.Migration):

    dependencies = [
        ('boxui', '0015_goods_note_combined_info'),
    ]

    operations = [
        migrations.RunPython(fill_notes, migrations.RunPython.noop),
    ]

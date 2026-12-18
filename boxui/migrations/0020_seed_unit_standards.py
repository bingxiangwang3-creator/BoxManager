from django.db import migrations

UNIT_STANDARDS = [
    ('电阻', 'Ω', '欧, 欧姆, ohm, ohms', 10),
    ('电阻', 'mΩ', '毫欧, 毫欧姆, milliohm', 11),
    ('电阻', 'kΩ', '千欧, 千欧姆, km, kohm, kilohm', 12),
    ('电阻', 'MΩ', '兆欧, 兆欧姆, megohm', 13),
    ('电容', 'F', '法拉, 法, farad', 20),
    ('电容', 'mF', '毫法', 21),
    ('电容', 'uF', '微法, uf, µF, μF', 22),
    ('电容', 'nF', '纳法, nf', 23),
    ('电容', 'pF', '皮法, 微微法, pf', 24),
    ('电感', 'H', '亨, 亨利, henry', 30),
    ('电感', 'mH', '毫亨', 31),
    ('电感', 'uH', '微亨, uh, µH, μH', 32),
    ('电感', 'nH', '纳亨, nh', 33),
    ('频率', 'Hz', '赫兹, 赫', 40),
    ('频率', 'kHz', '千赫, 千赫兹', 41),
    ('频率', 'MHz', '兆赫, 兆赫兹', 42),
    ('频率', 'GHz', '吉赫, 吉赫兹', 43),
    ('电压', 'V', '伏, 伏特, volt', 50),
    ('电压', 'mV', '毫伏', 51),
    ('电压', 'kV', '千伏', 52),
    ('电流', 'A', '安, 安培, amp', 60),
    ('电流', 'mA', '毫安', 61),
    ('电流', 'uA', '微安, µA, μA', 62),
    ('功率', 'W', '瓦, 瓦特, watt', 70),
    ('功率', 'mW', '毫瓦', 71),
    ('功率', 'kW', '千瓦', 72),
    ('其他', '%', '百分, 百分比', 80),
]


def seed_unit_standards(apps, schema_editor):
    UnitStandard = apps.get_model('boxui', 'UnitStandard')
    for category, unit, aliases, sort_order in UNIT_STANDARDS:
        UnitStandard.objects.update_or_create(
            unit=unit,
            defaults={
                'category': category,
                'aliases': aliases,
                'sort_order': sort_order,
                'creater': 'system',
            },
        )


class Migration(migrations.Migration):

    dependencies = [
        ('boxui', '0019_unitstandard'),
    ]

    operations = [
        migrations.RunPython(seed_unit_standards, migrations.RunPython.noop),
    ]

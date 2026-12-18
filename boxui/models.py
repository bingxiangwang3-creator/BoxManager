from django.db import models
from django.utils import timezone


class Goods(models.Model):
    goods_code = models.CharField(max_length=255, unique=True)
    goods_name = models.CharField(max_length=255, blank=True, default='')
    goods_desc = models.CharField(max_length=500, blank=True, default='')
    goods_supplier = models.CharField(max_length=255, blank=True, default='')
    goods_unit = models.CharField(max_length=80, blank=True, default='个')
    goods_class = models.CharField(max_length=80, blank=True, default='')
    goods_brand = models.CharField(max_length=255, blank=True, default='')
    goods_shape = models.CharField(max_length=255, blank=True, default='')
    goods_specs = models.CharField(max_length=255, blank=True, default='')
    goods_tolerance = models.CharField(max_length=255, blank=True, default='')
    goods_power = models.CharField(max_length=255, blank=True, default='')
    goods_supplier_code = models.CharField(max_length=255, blank=True, default='')
    goods_note = models.TextField(blank=True, default='')
    safety_stock = models.BigIntegerField(default=10)
    goods_cost = models.DecimalField(max_digits=14, decimal_places=4, default=0)
    goods_price = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    creater = models.CharField(max_length=255, blank=True, default='')
    create_time = models.DateTimeField(auto_now_add=True)
    update_time = models.DateTimeField(auto_now=True, blank=True, null=True)

    class Meta:
        db_table = 'goods'
        ordering = ['goods_code']

    def __str__(self):
        return f'{self.goods_code} {self.goods_desc}'


class BoxLocation(models.Model):
    name = models.CharField(max_length=255, unique=True)
    creater = models.CharField(max_length=255, blank=True, default='')
    create_time = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'box_location'
        ordering = ['name']

    def __str__(self):
        return self.name


class DeviceBinding(models.Model):
    user = models.OneToOneField('auth.User', on_delete=models.CASCADE, related_name='device_binding')
    token = models.CharField(max_length=100, unique=True)
    create_time = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'device_binding'
        ordering = ['id']

    def __str__(self):
        return self.user.get_username()


class BoundDevice(models.Model):
    binding = models.ForeignKey(DeviceBinding, on_delete=models.CASCADE, related_name='devices')
    device_id = models.CharField(max_length=255)
    bound_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'bound_device'
        ordering = ['id']
        unique_together = [('binding', 'device_id')]

    def __str__(self):
        return f'{self.binding.user.get_username()} {self.device_id}'


class OperationLog(models.Model):
    user = models.CharField(max_length=255, blank=True, default='')
    action = models.CharField(max_length=100)
    target = models.CharField(max_length=255, blank=True, default='')
    detail = models.TextField(blank=True, default='')
    create_time = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'operation_log'
        ordering = ['-id']

    def __str__(self):
        return f'{self.create_time} {self.user} {self.action} {self.target}'


class BoxLocationRecord(models.Model):
    ACTION_CHOICES = [
        ('add', '盒子入库'),
        ('delete', '盒子删除'),
        ('move_in', '盒子移入'),
        ('move_out', '盒子移出'),
    ]

    location = models.CharField(max_length=255)
    bin_name = models.CharField(max_length=255)
    action = models.CharField(max_length=20, choices=ACTION_CHOICES)
    note = models.TextField(blank=True, default='')
    creater = models.CharField(max_length=255, blank=True, default='')
    create_time = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'box_location_record'
        ordering = ['-id']

    def __str__(self):
        return f'{self.location} {self.bin_name} {self.action}'


class BoxMeta(models.Model):
    bin_name = models.CharField(max_length=255, unique=True)
    location = models.CharField(max_length=255, blank=True, default='')
    note = models.CharField(max_length=500, blank=True, default='')
    creater = models.CharField(max_length=255, blank=True, default='')
    deleted_at = models.DateTimeField(null=True, blank=True, db_index=True)
    deleted_by = models.CharField(max_length=255, blank=True, default='')
    create_time = models.DateTimeField(auto_now_add=True)
    update_time = models.DateTimeField(auto_now=True, blank=True, null=True)

    class Meta:
        db_table = 'boxui_boxmeta'
        ordering = ['bin_name']


class StockBin(models.Model):
    bin_name = models.CharField(max_length=255, db_index=True)
    goods_code = models.CharField(max_length=255, db_index=True)
    goods_desc = models.CharField(max_length=500, blank=True, default='')
    goods_qty = models.BigIntegerField(default=0)
    create_time = models.DateTimeField(auto_now_add=True)
    update_time = models.DateTimeField(auto_now=True, blank=True, null=True)

    class Meta:
        db_table = 'stockbin'
        ordering = ['bin_name', 'goods_code']
        unique_together = (('bin_name', 'goods_code'),)


class PurchaseRecord(models.Model):
    goods_code = models.CharField(max_length=255)
    goods_desc = models.CharField(max_length=500, blank=True, default='')
    supplier = models.CharField(max_length=255, blank=True, default='')
    qty = models.BigIntegerField(default=0)
    unit_price = models.DecimalField(max_digits=14, decimal_places=4, default=0)
    total_price = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    bin_name = models.CharField(max_length=255, blank=True, default='')
    purchase_date = models.DateField(null=True, blank=True)
    note = models.CharField(max_length=500, blank=True, default='')
    creater = models.CharField(max_length=255, blank=True, default='')
    create_time = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'boxui_purchaserecord'
        ordering = ['-id']


class LedgerBuyer(models.Model):
    name = models.CharField(max_length=255, unique=True)
    creater = models.CharField(max_length=255, blank=True, default='')
    create_time = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'ledger_buyer'
        ordering = ['name']

    def __str__(self):
        return self.name


class LedgerEntry(models.Model):
    KIND_CHOICES = [
        ('component', '元件'),
        ('equipment', '设备'),
    ]
    kind = models.CharField(max_length=20, choices=KIND_CHOICES, default='component')
    buyer = models.CharField(max_length=255, blank=True, default='')
    target_code = models.CharField(max_length=255)
    target_name = models.CharField(max_length=255, blank=True, default='')
    target_model = models.CharField(max_length=255, blank=True, default='')
    target_desc = models.CharField(max_length=500, blank=True, default='')
    qty = models.BigIntegerField(default=1)
    unit = models.CharField(max_length=80, blank=True, default='个')
    unit_price = models.DecimalField(max_digits=18, decimal_places=10, default=0)
    total_price = models.DecimalField(max_digits=28, decimal_places=10, default=0)
    note = models.CharField(max_length=500, blank=True, default='')
    occurred_at = models.DateTimeField(default=timezone.now)
    creater = models.CharField(max_length=255, blank=True, default='')
    create_time = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'ledger_entry'
        ordering = ['-occurred_at', '-id']

    def __str__(self):
        return f'{self.kind} {self.target_code} {self.qty} {self.total_price}'


class UsageRecord(models.Model):
    ACTION_CHOICES = [
        ('take', '取用'),
        ('move_out', '移出'),
        ('move_in', '移入'),
    ]
    action = models.CharField(max_length=20, choices=ACTION_CHOICES, default='take')
    goods_code = models.CharField(max_length=255)
    goods_desc = models.CharField(max_length=500, blank=True, default='')
    qty = models.BigIntegerField(default=0)
    bin_name = models.CharField(max_length=255, blank=True, default='')
    note = models.CharField(max_length=500, blank=True, default='')
    creater = models.CharField(max_length=255, blank=True, default='')
    create_time = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'boxui_usagerecord'
        ordering = ['-id']


class UnitStandard(models.Model):
    category = models.CharField(max_length=50, blank=True, default='其他')
    unit = models.CharField(max_length=80, unique=True)
    aliases = models.TextField(blank=True, default='')
    sort_order = models.IntegerField(default=0)
    creater = models.CharField(max_length=255, blank=True, default='')
    create_time = models.DateTimeField(auto_now_add=True)
    update_time = models.DateTimeField(auto_now=True, blank=True, null=True)

    class Meta:
        db_table = 'boxui_unitstandard'
        ordering = ['sort_order', 'id']


class EquipmentLocation(models.Model):
    code = models.CharField(max_length=80, unique=True)
    name = models.CharField(max_length=255)
    note = models.CharField(max_length=500, blank=True, default='')
    creater = models.CharField(max_length=255, blank=True, default='')
    create_time = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'boxui_equipmentlocation'
        ordering = ['code']


class Equipment(models.Model):
    STATUS_CHOICES = [
        ('in_use', '在位'),
        ('lent', '借用中'),
    ]
    code = models.CharField(max_length=80, unique=True)
    name = models.CharField(max_length=255)
    equip_type = models.CharField(max_length=80, blank=True, default='')
    brand = models.CharField(max_length=255, blank=True, default='')
    model = models.CharField(max_length=255, blank=True, default='')
    serial = models.CharField(max_length=255, blank=True, default='')
    location_code = models.CharField(max_length=80, blank=True, default='')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='in_use')
    borrower = models.CharField(max_length=255, blank=True, default='')
    purchase_date = models.DateField(null=True, blank=True)
    price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    warranty_until = models.DateField(null=True, blank=True)
    calibration_until = models.DateField(null=True, blank=True)
    note = models.CharField(max_length=1000, blank=True, default='')
    image = models.ImageField(upload_to='equipment/', blank=True, null=True)
    creater = models.CharField(max_length=255, blank=True, default='')
    create_time = models.DateTimeField(auto_now_add=True)
    update_time = models.DateTimeField(auto_now=True, blank=True, null=True)

    class Meta:
        db_table = 'boxui_equipment'
        ordering = ['code']

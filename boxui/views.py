import base64
import csv
import io
import json
import math
import os
import re
import secrets
import socket
import subprocess
import tempfile
import uuid
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

import qrcode
import qrcode.image.pure
import qrcode.image.svg
from PIL import Image
from django.conf import settings
from django.contrib.auth import authenticate, login, update_session_auth_hash
from django.contrib.auth.models import User
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .models import BoundDevice, BoxLocation, BoxLocationRecord, BoxMeta, DeviceBinding, Equipment, EquipmentLocation, Goods, LedgerBuyer, LedgerEntry, OperationLog, PurchaseRecord, StockBin, UnitStandard, UsageRecord
from .printer import print_label, PRINTER_NAME
from .electrical_search import is_value_query, normalize_text, text_matches
from .backup import backup_database

LEDGER_PRICE_MAX = Decimal('99999999')
LEDGER_PRICE_QUANTUM = Decimal('0.0000000001')


def _json_error(message, status=400):
    return JsonResponse({'ok': False, 'error': message}, status=status)


def _location_sort_key(name):
    """Sort cabinets first, then tables, then other locations.

    Within each group use a natural name order so 2号柜 comes before 10号柜.
    """
    text = str(name or '').strip()
    if '柜' in text:
        group = 0
    elif '桌' in text:
        group = 1
    else:
        group = 2
    parts = []
    for part in re.split(r'(\d+)', text):
        if not part:
            continue
        if part.isdigit():
            parts.append((0, int(part)))
        else:
            parts.append((1, part))
    return (group, tuple(parts), text)


def _remember_box_location(name, creater=''):
    location = str(name or '').strip()
    if location:
        BoxLocation.objects.get_or_create(name=location, defaults={'creater': creater})
    return location


def _record_box_event(location, bin_name, action, note='', creater=''):
    name = str(location or '').strip()
    if not name:
        return
    BoxLocationRecord.objects.create(
        location=name,
        bin_name=bin_name,
        action=action,
        note=str(note or ''),
        creater=str(creater or ''),
    )


def _log_operation(user_name, action, target='', detail=''):
    OperationLog.objects.create(
        user=str(user_name or ''),
        action=str(action or ''),
        target=str(target or ''),
        detail=str(detail or ''),
    )


def _can_manage_accounts(user):
    return bool(user and (user.is_superuser or user.username == 'admin'))


def _public_host_for(request):
    host = request.get_host()
    public_host = _public_host()
    if public_host:
        return public_host
    if host.startswith('127.0.0.1') or host.startswith('localhost'):
        return f'{_lan_ip()}:{request.get_port()}'
    return host


def _bind_url(request, token):
    return f'http://{_public_host_for(request)}/box/bind/?token={quote(token, safe="")}'


def _body(request):
    try:
        return json.loads(request.body.decode('utf-8') or '{}')
    except Exception:
        return {}


def _require_auth(request):
    if not request.user or not request.user.is_authenticated:
        return None, _json_error('请先登录', 401)
    return request.user, None


def _parse_date(value):
    if not value:
        return None
    try:
        return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()
    except Exception:
        return None


def _parse_datetime(value):
    if not value:
        return None
    text = str(value).strip()
    try:
        if text.endswith('Z'):
            text = text[:-1] + '+00:00'
        parsed = datetime.fromisoformat(text)
        if timezone.is_aware(parsed):
            parsed = timezone.make_naive(parsed, timezone.get_current_timezone())
        return parsed
    except Exception:
        return None


def _decimal(value, default='0'):
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def _public_host():
    try:
        path = os.path.join(str(settings.BASE_DIR), 'lan_host.txt')
        if os.path.exists(path):
            value = open(path, 'r', encoding='utf-8').read().strip()
            if value:
                return value
    except Exception:
        pass
    return ''


def _lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.5)
        s.connect(('8.8.8.8', 80))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith('127.'):
            return ip
    except Exception:
        pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith('127.'):
            return ip
    except Exception:
        pass
    return '127.0.0.1'


def _purge_expired_deleted_boxes():
    cutoff = timezone.now() - timedelta(days=30)
    expired = list(BoxMeta.objects.filter(deleted_at__isnull=False, deleted_at__lt=cutoff))
    if not expired:
        return
    with transaction.atomic():
        for box in expired:
            StockBin.objects.filter(bin_name=box.bin_name).delete()
            PurchaseRecord.objects.filter(bin_name=box.bin_name).delete()
            UsageRecord.objects.filter(bin_name=box.bin_name).delete()
            box.delete()


def _ensure_bin(code, creater):
    box, created = BoxMeta.objects.get_or_create(
        bin_name=code,
        defaults={'creater': creater},
    )
    return box


def _goods_map(codes):
    if not codes:
        return {}
    return {g.goods_code: g for g in Goods.objects.filter(goods_code__in=codes)}


def _box_summary(box, stock_rows, goods_map):
    contents = []
    total_qty = 0
    for row in stock_rows:
        if row.goods_qty <= 0:
            continue
        g = goods_map.get(row.goods_code)
        contents.append({
            'goods_code': row.goods_code,
            'name': getattr(g, 'goods_name', '') if g else '',
            'goods_desc': row.goods_desc,
            'qty': row.goods_qty,
            'category': getattr(g, 'goods_class', '') if g else '',
            'parameter': getattr(g, 'goods_specs', '') if g else '',
            'package': getattr(g, 'goods_shape', '') if g else '',
            'tolerance': getattr(g, 'goods_tolerance', '') if g else '',
            'power': getattr(g, 'goods_power', '') if g else '',
            'brand': getattr(g, 'goods_brand', '') if g else '',
            'supplier': getattr(g, 'goods_supplier', '') if g else '',
            'supplier_code': getattr(g, 'goods_supplier_code', '') if g else '',
            'note': getattr(g, 'goods_note', '') if g else '',
            'unit': getattr(g, 'goods_unit', '') if g else '',
            'safety_stock': int(getattr(g, 'safety_stock', 0) or 0) if g else 0,
            'low': bool(g and g.safety_stock and row.goods_qty <= g.safety_stock),
        })
        total_qty += row.goods_qty
    low_count = sum(1 for c in contents if c['low'])
    return {
        'bin_name': box.bin_name,
        'location': box.location,
        'note': box.note,
        'create_date': (timezone.localtime(box.create_time) if timezone.is_aware(box.create_time) else box.create_time).strftime('%Y-%m-%d') if box.create_time else '',
        'item_count': len(contents),
        'total_qty': total_qty,
        'low_count': low_count,
        'contents': contents,
    }


@never_cache
@require_http_methods(['GET'])
def box_page(request):
    return render(request, 'boxui/index.html')


@never_cache
@require_http_methods(['GET'])
def favicon(request):
    path = os.path.join(settings.BASE_DIR, 'assets', 'favicon.ico')
    if not os.path.isfile(path):
        return HttpResponse(status=404)
    return FileResponse(open(path, 'rb'), content_type='image/x-icon')


@require_http_methods(['GET'])
def bind_page(request):
    return render(request, 'boxui/bind.html')


@csrf_exempt
@require_http_methods(['POST'])
def api_guest_login(request):
    if request.user.is_authenticated:
        return JsonResponse({
            'ok': True,
            'name': request.user.get_username(),
            'guest': request.user.username.startswith('游客-'),
        })
    now = timezone.now()
    if timezone.is_aware(now):
        now = timezone.localtime(now)
    base_name = '游客-' + now.strftime('%Y-%m-%d %H:%M:%S')
    name = base_name
    suffix = 2
    while User.objects.filter(username=name).exists():
        name = base_name + '-' + str(suffix)
        suffix += 1
    guest = User(username=name)
    guest.set_unusable_password()
    guest.save()
    login(request, guest, backend='django.contrib.auth.backends.ModelBackend')
    _log_operation(name, '游客进入', name, '未注册用户自动进入')
    return JsonResponse({'ok': True, 'name': name, 'guest': True})


@csrf_exempt
@require_http_methods(['POST'])
def api_login(request):
    data = _body(request)
    username = str(data.get('name') or data.get('username') or '').strip()
    user = authenticate(request, username=username, password=str(data.get('password', '')))
    if not user:
        return _json_error('用户名或密码错误', 401)
    if DeviceBinding.objects.filter(user=user).exists():
        return _json_error('这个账号请使用绑定链接登录', 400)
    login(request, user)
    return JsonResponse({'ok': True, 'name': user.get_username(), 'openid': '', 'can_manage_accounts': _can_manage_accounts(user)})


@csrf_exempt
@require_http_methods(['POST'])
def api_change_password(request):
    user, error = _require_auth(request)
    if error:
        return error
    if not _can_manage_accounts(user):
        return _json_error('只有管理员可以修改密码', 403)
    data = _body(request)
    current = str(data.get('current_password') or '')
    new_password = str(data.get('new_password') or '')
    confirm = str(data.get('confirm_password') or '')
    if not user.check_password(current):
        return _json_error('当前密码不正确', 400)
    if len(new_password) < 6:
        return _json_error('新密码至少 6 位', 400)
    if new_password != confirm:
        return _json_error('两次输入的新密码不一致', 400)
    if new_password == current:
        return _json_error('新密码不能和当前密码相同', 400)
    user.set_password(new_password)
    user.save(update_fields=['password'])
    update_session_auth_hash(request, user)
    _log_operation(user.get_username(), '修改管理员密码', user.get_username(), '')
    return JsonResponse({'ok': True, 'message': '管理员密码已修改'})


@require_http_methods(['GET'])
def api_me(request):
    user, error = _require_auth(request)
    if error:
        return error
    return JsonResponse({'ok': True, 'name': user.get_username(), 'openid': '', 'can_manage_accounts': _can_manage_accounts(user)})


@require_http_methods(['GET'])
def api_boxes(request):
    user, error = _require_auth(request)
    if error:
        return error
    _purge_expired_deleted_boxes()
    boxes = list(BoxMeta.objects.filter(deleted_at__isnull=True).order_by('create_time', 'id'))
    rows = list(StockBin.objects.filter(goods_qty__gt=0))
    goods_map = _goods_map({r.goods_code for r in rows})
    by_bin = {}
    for row in rows:
        by_bin.setdefault(row.bin_name, []).append(row)
    result = [_box_summary(box, by_bin.get(box.bin_name, []), goods_map) for box in boxes]
    latest = BoxMeta.objects.filter(deleted_at__isnull=True).order_by('-create_time').first()
    box_locations = sorted(BoxLocation.objects.values_list('name', flat=True), key=_location_sort_key)
    return JsonResponse({'ok': True, 'boxes': result, 'box_locations': box_locations, 'last_box_code': latest.bin_name if latest else ''})


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def api_box_locations(request):
    user, error = _require_auth(request)
    if error:
        return error
    if request.method == 'GET':
        locations = sorted(BoxLocation.objects.values_list('name', flat=True), key=_location_sort_key)
        return JsonResponse({'ok': True, 'locations': locations})
    data = _body(request)
    name = str(data.get('name') or '').strip()
    if not name:
        return _json_error('请输入库位名称')
    if BoxLocation.objects.filter(name=name).exists():
        return _json_error('这个库位已经存在', 409)
    BoxLocation.objects.create(name=name, creater=user.get_username())
    _log_operation(user.get_username(), '新建库位', name)
    return JsonResponse({'ok': True, 'location': name})


def _device_time_text(value):
    if not value:
        return ''
    if timezone.is_aware(value):
        value = timezone.localtime(value)
    return value.strftime('%Y-%m-%d %H:%M')


def _account_payload(request, binding):
    user = binding.user
    devices = list(binding.devices.all())
    latest = max((device.bound_at for device in devices if device.bound_at), default=None)
    return {
        'name': user.get_username(),
        'bound': bool(devices),
        'bound_at': _device_time_text(latest),
        'device_count': len(devices),
        'devices': [
            {
                'id': device.id,
                'device_id': device.device_id,
                'label': '设备 ' + str(index + 1),
                'bound_at': _device_time_text(device.bound_at),
            }
            for index, device in enumerate(devices)
        ],
        'bind_link': _bind_url(request, binding.token),
        'token': binding.token,
        'qr_url': '/box/api/account-qr/?name=' + quote(user.get_username(), safe=''),
    }


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def api_accounts(request):
    user, error = _require_auth(request)
    if error:
        return error
    if not _can_manage_accounts(user):
        return _json_error('只有管理员可以管理账号', 403)
    if request.method == 'GET':
        bindings = DeviceBinding.objects.select_related('user').prefetch_related('devices').order_by('id')
        return JsonResponse({'ok': True, 'accounts': [_account_payload(request, binding) for binding in bindings]})
    data = _body(request)
    name = str(data.get('name') or '').strip()
    if not name:
        return _json_error('请输入账号名称')
    if len(name) > 150:
        return _json_error('账号名称不能超过 150 个字')
    try:
        UnicodeUsernameValidator()(name)
    except ValidationError:
        return _json_error('账号名称只能包含文字、数字和 @ . + - _')
    if User.objects.filter(username__iexact=name).exists():
        return _json_error('这个账号已经存在', 409)
    with transaction.atomic():
        account = User(username=name)
        account.set_unusable_password()
        account.save()
        binding = DeviceBinding.objects.create(user=account, token=secrets.token_urlsafe(24))
    _log_operation(user.get_username(), '新建账号', name)
    return JsonResponse({'ok': True, 'account': _account_payload(request, binding)})


@require_http_methods(['GET'])
def api_account_qr(request):
    user, error = _require_auth(request)
    if error:
        return error
    if not _can_manage_accounts(user):
        return _json_error('只有管理员可以管理账号', 403)
    name = str(request.GET.get('name') or '').strip()
    binding = DeviceBinding.objects.filter(user__username=name).first()
    if not binding:
        return _json_error('账号不存在', 404)
    img = qrcode.make(_bind_url(request, binding.token), image_factory=qrcode.image.svg.SvgPathImage)
    return HttpResponse(img.to_string(), content_type='image/svg+xml')


@csrf_exempt
@require_http_methods(['POST'])
def api_account_reset(request):
    user, error = _require_auth(request)
    if error:
        return error
    if not _can_manage_accounts(user):
        return _json_error('只有管理员可以管理账号', 403)
    data = _body(request)
    name = str(data.get('name') or '').strip()
    binding = DeviceBinding.objects.select_related('user').filter(user__username=name).first()
    if not binding:
        return _json_error('账号不存在', 404)
    binding.token = secrets.token_urlsafe(24)
    binding.save(update_fields=['token'])
    binding.devices.all().delete()
    binding.user.set_unusable_password()
    binding.user.save(update_fields=['password'])
    _log_operation(user.get_username(), '重置绑定码', name)
    return JsonResponse({'ok': True, 'account': _account_payload(request, binding)})


@csrf_exempt
@require_http_methods(['POST'])
def api_account_delete(request):
    user, error = _require_auth(request)
    if error:
        return error
    if not _can_manage_accounts(user):
        return _json_error('只有管理员可以管理账号', 403)
    data = _body(request)
    name = str(data.get('name') or '').strip()
    account = User.objects.filter(username=name).first()
    if not account:
        return _json_error('账号不存在', 404)
    if account.username == 'admin' or account.is_superuser:
        return _json_error('不能删除管理员账号', 400)
    account.delete()
    _log_operation(user.get_username(), '删除账号', name)
    return JsonResponse({'ok': True, 'name': name})


@csrf_exempt
@require_http_methods(['POST'])
def api_bind_device(request):
    data = _body(request)
    token = str(data.get('token') or '').strip()
    device_id = str(data.get('device_id') or '').strip()
    if not token or not device_id:
        return _json_error('缺少绑定信息')
    if len(device_id) > 255:
        return _json_error('设备标识过长')
    binding = DeviceBinding.objects.select_related('user').filter(token=token).first()
    if not binding:
        return _json_error('绑定链接无效或已重置', 404)
    if not binding.user.is_active:
        return _json_error('这个账号已停用', 403)
    created = False
    if not BoundDevice.objects.filter(binding=binding, device_id=device_id).exists():
        BoundDevice.objects.create(binding=binding, device_id=device_id)
        created = True
    login(request, binding.user, backend='django.contrib.auth.backends.ModelBackend')
    _log_operation(
        binding.user.get_username(),
        '绑定设备' if created else '设备登录',
        binding.user.get_username(),
        '设备 ' + device_id[:12],
    )
    return JsonResponse({
        'ok': True,
        'name': binding.user.get_username(),
        'device_count': binding.devices.count(),
    })


@require_http_methods(['GET'])
def api_operation_logs(request):
    user, error = _require_auth(request)
    if error:
        return error
    logs = []
    for item in OperationLog.objects.order_by('-create_time', '-id')[:30]:
        created = timezone.localtime(item.create_time) if timezone.is_aware(item.create_time) else item.create_time
        logs.append({
            'id': item.id,
            'time': created.strftime('%Y-%m-%d %H:%M:%S') if created else '',
            'user': item.user,
            'action': item.action,
            'target': item.target,
            'detail': item.detail,
        })
    return JsonResponse({'ok': True, 'logs': logs})


def _ledger_entry_payload(item):
    occurred = item.occurred_at or item.create_time
    if occurred and timezone.is_aware(occurred):
        occurred = timezone.localtime(occurred)
    return {
        'id': item.id,
        'kind': item.kind,
        'kind_label': item.get_kind_display(),
        'buyer': item.buyer,
        'target_code': item.target_code,
        'target_name': item.target_name,
        'target_model': item.target_model or (item.target_desc if item.kind == 'equipment' else item.target_code),
        'target_desc': item.target_desc,
        'qty': item.qty,
        'unit': item.unit,
        'unit_price': f'{item.unit_price:.10f}',
        'total_price': f'{item.total_price:.10f}',
        'note': item.note,
        'creater': item.creater,
        'time': occurred.strftime('%Y-%m-%d %H:%M') if occurred else '',
        'date': occurred.strftime('%Y-%m-%d') if occurred else '',
    }


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def api_ledger(request):
    user, error = _require_auth(request)
    if error:
        return error
    if request.method == 'GET':
        qs = LedgerEntry.objects.all().order_by('-occurred_at', '-id')
        kind = str(request.GET.get('kind') or '').strip()
        if kind in ('component', 'equipment'):
            qs = qs.filter(kind=kind)
        buyer = str(request.GET.get('buyer') or '').strip()
        if buyer:
            qs = qs.filter(buyer=buyer)
        entries = [_ledger_entry_payload(item) for item in qs]
        total_amount = sum((item.total_price for item in qs), Decimal('0'))
        component_count = sum(1 for item in qs if item.kind == 'component')
        equipment_count = sum(1 for item in qs if item.kind == 'equipment')
        buyers = list(LedgerBuyer.objects.order_by('name').values_list('name', flat=True))
        return JsonResponse({
            'ok': True,
            'buyers': buyers,
            'summary': {
                'count': len(entries),
                'component_count': component_count,
                'equipment_count': equipment_count,
                'total_amount': f'{total_amount:.10f}',
            },
            'entries': entries,
        })

    data = _body(request)
    buyer = str(data.get('buyer') or '').strip()
    name = str(data.get('name') or '').strip()
    model = str(data.get('model') or '').strip()
    param = str(data.get('param') or data.get('goods_desc') or '').strip()
    kind = str(data.get('kind') or 'component').strip()
    if not buyer:
        return _json_error('请选择购买人')
    if not name:
        return _json_error('请填写名称')
    if kind not in ('component', 'equipment'):
        return _json_error('类型不正确')
    unit = str(data.get('unit') or ('台' if kind == 'equipment' else '个')).strip()
    if len(unit) > 80:
        return _json_error('单位过长')
    try:
        qty = int(data.get('qty') or 0)
    except Exception:
        return _json_error('数量格式不正确')
    if qty <= 0:
        return _json_error('数量必须大于 0')
    unit_price = _decimal(data.get('unit_price', data.get('price', 0)))
    total_price = _decimal(data.get('total_price', 0))
    if unit_price < 0 or total_price < 0:
        return _json_error('价格不能为负数')
    if unit_price > LEDGER_PRICE_MAX:
        return _json_error('单价不能超过 99999999')
    unit_price = unit_price.quantize(LEDGER_PRICE_QUANTUM)
    if total_price <= 0 and unit_price > 0:
        total_price = unit_price * qty
    if total_price > 0:
        unit_price = (total_price / qty).quantize(LEDGER_PRICE_QUANTUM)
    if unit_price > LEDGER_PRICE_MAX:
        return _json_error('单价不能超过 99999999')
    total_price = total_price.quantize(LEDGER_PRICE_QUANTUM)
    occurred_raw = data.get('occurred_at') or data.get('time')
    occurred_at = _parse_datetime(occurred_raw) if occurred_raw else timezone.now()
    if occurred_raw and not occurred_at:
        return _json_error('时间格式不正确')
    buyer_obj = LedgerBuyer.objects.filter(name__iexact=buyer).first()
    if not buyer_obj:
        buyer_obj = LedgerBuyer.objects.create(name=buyer, creater=user.get_username())
    entry = LedgerEntry.objects.create(
        kind=kind,
        buyer=buyer_obj.name,
        target_code=model or name,
        target_name=name,
        target_model=model,
        target_desc=param,
        qty=qty,
        unit=unit,
        unit_price=unit_price,
        total_price=total_price,
        note=str(data.get('note') or '').strip(),
        occurred_at=occurred_at,
        creater=user.get_username(),
    )
    _log_operation(user.get_username(), '添加账目', name, f'{buyer_obj.name} · {qty} {unit} · {total_price}')
    return JsonResponse({'ok': True, 'entry': _ledger_entry_payload(entry)})


@csrf_exempt
@require_http_methods(['PUT', 'PATCH', 'DELETE'])
def api_ledger_detail(request, pk):
    user, error = _require_auth(request)
    if error:
        return error
    entry = LedgerEntry.objects.filter(id=pk).first()
    if not entry:
        return _json_error('账目不存在', 404)
    if request.method == 'DELETE':
        name = entry.target_name
        entry.delete()
        _log_operation(user.get_username(), '删除账目', name)
        return JsonResponse({'ok': True})
    data = _body(request)
    buyer = str(data.get('buyer') if 'buyer' in data else entry.buyer).strip()
    name = str(data.get('name') if 'name' in data else entry.target_name).strip()
    if not buyer:
        return _json_error('请选择购买人')
    if not name:
        return _json_error('请填写名称')
    model = str(data.get('model') if 'model' in data else entry.target_model).strip()
    param = str(data.get('param') if 'param' in data else entry.target_desc).strip()
    note = str(data.get('note') if 'note' in data else entry.note).strip()
    try:
        qty = int(data.get('qty') if 'qty' in data else entry.qty)
    except Exception:
        return _json_error('数量格式不正确')
    if qty <= 0:
        return _json_error('数量必须大于 0')
    unit = str(data.get('unit') if 'unit' in data else entry.unit).strip() or ('台' if entry.kind == 'equipment' else '个')
    unit_price = _decimal(data.get('unit_price') if 'unit_price' in data else entry.unit_price)
    total_price = _decimal(data.get('total_price', 0))
    if unit_price < 0 or total_price < 0:
        return _json_error('价格不能为负数')
    if unit_price > LEDGER_PRICE_MAX:
        return _json_error('单价不能超过 99999999')
    unit_price = unit_price.quantize(LEDGER_PRICE_QUANTUM)
    if total_price <= 0 and unit_price > 0:
        total_price = unit_price * qty
    if total_price > 0:
        unit_price = (total_price / qty).quantize(LEDGER_PRICE_QUANTUM)
    if unit_price > LEDGER_PRICE_MAX:
        return _json_error('单价不能超过 99999999')
    total_price = total_price.quantize(LEDGER_PRICE_QUANTUM)
    occurred_raw = data.get('occurred_at') if 'occurred_at' in data else None
    occurred_at = entry.occurred_at
    if occurred_raw:
        occurred_at = _parse_datetime(occurred_raw)
        if not occurred_at:
            return _json_error('时间格式不正确')
    buyer_obj = LedgerBuyer.objects.filter(name__iexact=buyer).first()
    if not buyer_obj:
        buyer_obj = LedgerBuyer.objects.create(name=buyer, creater=user.get_username())
    entry.buyer = buyer_obj.name
    entry.target_code = model or name
    entry.target_name = name
    entry.target_model = model
    entry.target_desc = param
    entry.qty = qty
    entry.unit = unit
    entry.unit_price = unit_price
    entry.total_price = total_price
    entry.note = note
    entry.occurred_at = occurred_at
    entry.save()
    _log_operation(user.get_username(), '修改账目', name)
    return JsonResponse({'ok': True, 'entry': _ledger_entry_payload(entry)})


@require_http_methods(['GET'])
def api_ledger_export(request):
    user, error = _require_auth(request)
    if error:
        return error
    qs = LedgerEntry.objects.all().order_by('occurred_at', 'id')
    buyer = str(request.GET.get('buyer') or '').strip()
    if buyer:
        qs = qs.filter(buyer=buyer)
    start_raw = str(request.GET.get('start') or '').strip()
    end_raw = str(request.GET.get('end') or '').strip()
    start_date = _parse_date(start_raw) if start_raw else None
    end_date = _parse_date(end_raw) if end_raw else None
    if start_raw and not start_date:
        return _json_error('开始日期格式不正确')
    if end_raw and not end_date:
        return _json_error('结束日期格式不正确')
    if start_date:
        qs = qs.filter(occurred_at__date__gte=start_date)
    if end_date:
        qs = qs.filter(occurred_at__date__lte=end_date)

    headers = ['时间', '购买人', '名称', '型号', '参数', '数量', '单位', '单价（元）', '金额（元）', '备注']
    rows = []
    total_amount = Decimal('0')
    for item in qs:
        occurred = item.occurred_at or item.create_time
        if occurred and timezone.is_aware(occurred):
            occurred = timezone.localtime(occurred)
        rows.append([
            occurred.strftime('%Y-%m-%d %H:%M') if occurred else '',
            item.buyer,
            item.target_name,
            item.target_model or item.target_code,
            item.target_desc,
            item.qty,
            item.unit,
            item.unit_price,
            item.total_price,
            item.note,
        ])
        total_amount += item.total_price
    stamp = timezone.now().strftime('%Y%m%d-%H%M%S')
    buf = io.StringIO(newline='')
    writer = csv.writer(buf)
    writer.writerow(headers)
    for row in rows:
        writer.writerow(row[:7] + [f'{row[7]:.10f}', f'{row[8]:.10f}', row[9]])
    writer.writerow(['总额', '', '', '', '', '', '', '', f'{total_amount:.10f}', ''])
    response = HttpResponse(('\ufeff' + buf.getvalue()).encode('utf-8'), content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="ledger-{stamp}.csv"'
    return response


@csrf_exempt
@require_http_methods(['GET', 'POST', 'PUT', 'PATCH', 'DELETE'])
def api_ledger_buyers(request):
    user, error = _require_auth(request)
    if error:
        return error
    if request.method == 'GET':
        return JsonResponse({'ok': True, 'buyers': list(LedgerBuyer.objects.order_by('name').values_list('name', flat=True))})
    data = _body(request)
    if request.method in ('PUT', 'PATCH'):
        old_name = str(data.get('old_name') or '').strip()
        new_name = str(data.get('new_name') or data.get('name') or '').strip()
        if not old_name or not new_name:
            return _json_error('请输入购买人名称')
        if len(new_name) > 255:
            return _json_error('购买人名称过长')
        buyer = LedgerBuyer.objects.filter(name__iexact=old_name).first()
        if not buyer:
            return _json_error('购买人不存在', 404)
        actual_old = buyer.name
        if actual_old == new_name:
            return JsonResponse({'ok': True, 'buyer': {'id': buyer.id, 'name': buyer.name}})
        if LedgerBuyer.objects.filter(name__iexact=new_name).exclude(pk=buyer.pk).exists():
            return _json_error('这个购买人已经存在', 409)
        buyer.name = new_name
        buyer.save(update_fields=['name'])
        LedgerEntry.objects.filter(buyer=actual_old).update(buyer=new_name)
        _log_operation(user.get_username(), '修改购买人', actual_old, '改为 ' + new_name)
        return JsonResponse({'ok': True, 'buyer': {'id': buyer.id, 'name': buyer.name}})
    name = str(data.get('name') or '').strip()
    if not name:
        return _json_error('请输入购买人名称')
    if request.method == 'DELETE':
        buyer = LedgerBuyer.objects.filter(name__iexact=name).first()
        if not buyer:
            return _json_error('购买人不存在', 404)
        actual_name = buyer.name
        buyer.delete()
        _log_operation(user.get_username(), '删除购买人', actual_name)
        return JsonResponse({'ok': True, 'name': actual_name})
    if len(name) > 255:
        return _json_error('购买人名称过长')
    if LedgerBuyer.objects.filter(name__iexact=name).exists():
        return _json_error('这个购买人已经存在', 409)
    buyer = LedgerBuyer.objects.create(name=name, creater=user.get_username())
    _log_operation(user.get_username(), '添加购买人', name)
    return JsonResponse({'ok': True, 'buyer': {'id': buyer.id, 'name': buyer.name}})


@require_http_methods(['GET'])
def api_box_location_records(request):
    user, error = _require_auth(request)
    if error:
        return error
    location = str(request.GET.get('location') or '').strip()
    if not location:
        return _json_error('缺少库位')
    if not BoxLocation.objects.filter(name=location).exists() and not BoxMeta.objects.filter(location=location, deleted_at__isnull=True).exists():
        return _json_error('没有找到这个库位', 404)
    records = []
    for record in BoxLocationRecord.objects.filter(location=location).order_by('-id')[:200]:
        created = timezone.localtime(record.create_time) if timezone.is_aware(record.create_time) else record.create_time
        records.append({
            'id': record.id,
            'time': created.strftime('%Y-%m-%d %H:%M') if created else '',
            'action': record.action,
            'action_label': record.get_action_display(),
            'bin_name': record.bin_name,
            'note': record.note,
            'creater': record.creater,
        })
    return JsonResponse({'ok': True, 'location': location, 'records': records})


@csrf_exempt
@require_http_methods(['POST'])
def api_box_location_rename(request):
    user, error = _require_auth(request)
    if error:
        return error
    data = _body(request)
    old_name = str(data.get('old_name') or '').strip()
    new_name = str(data.get('new_name') or '').strip()
    if not old_name or not new_name:
        return _json_error('请输入库位名称')
    if old_name == new_name:
        return _json_error('新名称和原名称相同')
    location = BoxLocation.objects.filter(name=old_name).first()
    if not location:
        return _json_error('库位不存在', 404)
    if BoxLocation.objects.filter(name=new_name).exists():
        return _json_error('这个库位名称已经存在', 409)
    with transaction.atomic():
        BoxLocation.objects.filter(pk=location.pk).update(name=new_name)
        BoxMeta.objects.filter(location=old_name).update(location=new_name)
        BoxLocationRecord.objects.filter(location=old_name).update(location=new_name)
    _log_operation(user.get_username(), '编辑库位名称', new_name, old_name + ' → ' + new_name)
    return JsonResponse({'ok': True, 'location': new_name})


@csrf_exempt
@require_http_methods(['POST'])
def api_box_location_delete(request):
    user, error = _require_auth(request)
    if error:
        return error
    data = _body(request)
    name = str(data.get('name') or '').strip()
    location = BoxLocation.objects.filter(name=name).first()
    if not location:
        return _json_error('库位不存在', 404)
    if BoxMeta.objects.filter(location=name, deleted_at__isnull=True).exists():
        return _json_error('这个库位里还有盒子，不能删除', 400)
    location.delete()
    _log_operation(user.get_username(), '删除库位', name)
    return JsonResponse({'ok': True, 'location': name})


@csrf_exempt
@require_http_methods(['POST'])
def api_boxes_create(request):
    user, error = _require_auth(request)
    if error:
        return error
    data = _body(request)
    code = str(data.get('bin_name') or data.get('code') or '').strip()
    if not code:
        return _json_error('请输入盒子编号/库位编码')
    _purge_expired_deleted_boxes()
    existing = BoxMeta.objects.filter(bin_name=code).first()
    if existing:
        if existing.deleted_at:
            return _json_error('这个盒子编号在删除记录中，请先恢复或更换编号', 409)
        return _json_error('这个盒子编号已经存在', 409)
    box = _ensure_bin(code, user.get_username())
    box.location = _remember_box_location(data.get('location'), user.get_username())
    box.note = str(data.get('note') or '').strip()
    box.save()
    _record_box_event(box.location, code, 'add', '新建盒子', user.get_username())
    _log_operation(user.get_username(), '盒子入库', code, '库位 ' + (box.location or '未填写库位'))
    return JsonResponse({'ok': True, 'box': _box_summary(box, [], {})})


@csrf_exempt
@require_http_methods(['POST', 'PUT', 'PATCH'])
def api_box_update(request, code):
    user, error = _require_auth(request)
    if error:
        return error
    box = BoxMeta.objects.filter(bin_name=code, deleted_at__isnull=True).first()
    if not box:
        return _json_error('盒子不存在', 404)
    data = _body(request)
    old_location = box.location
    if 'location' in data:
        box.location = _remember_box_location(data.get('location'), user.get_username())
    if 'note' in data:
        box.note = str(data.get('note') or '').strip()
    box.save()
    if 'location' in data and old_location != box.location:
        if old_location:
            _record_box_event(old_location, code, 'move_out', '移到 ' + (box.location or '未填写库位'), user.get_username())
        if box.location:
            _record_box_event(box.location, code, 'move_in', '从 ' + (old_location or '未填写库位') + ' 移入', user.get_username())
    detail = ''
    if old_location != box.location:
        detail = '位置 ' + (old_location or '未填写库位') + ' → ' + (box.location or '未填写库位')
    _log_operation(user.get_username(), '编辑盒子', code, detail or '修改盒子信息')
    rows = list(StockBin.objects.filter(bin_name=code, goods_qty__gt=0).order_by('goods_code'))
    goods_map = _goods_map({r.goods_code for r in rows})
    return JsonResponse({'ok': True, 'box': _box_summary(box, rows, goods_map)})


@csrf_exempt
@require_http_methods(['POST', 'DELETE'])
def api_box_delete(request, code):
    user, error = _require_auth(request)
    if error:
        return error
    box = BoxMeta.objects.filter(bin_name=code, deleted_at__isnull=True).first()
    if not box:
        return _json_error('盒子不存在', 404)
    moved_types = StockBin.objects.filter(bin_name=code, goods_qty__gt=0).count()
    moved_qty = sum(StockBin.objects.filter(bin_name=code, goods_qty__gt=0).values_list('goods_qty', flat=True))
    try:
        backup_path = backup_database('before-delete-' + code)
    except Exception as exc:
        return _json_error('删除前备份失败，已取消删除：' + str(exc), 500)
    box.deleted_at = timezone.now()
    box.deleted_by = user.get_username()
    box.save(update_fields=['deleted_at', 'deleted_by', 'update_time'])
    _record_box_event(box.location, code, 'delete', '删除盒子', user.get_username())
    _log_operation(user.get_username(), '删除盒子', code, '库位 ' + (box.location or '未填写库位'))
    return JsonResponse({
        'ok': True,
        'bin_name': code,
        'deleted_types': moved_types,
        'deleted_qty': moved_qty,
        'backup': backup_path,
        'message': '盒子已移到删除记录，30 天内可以恢复',
    })


@require_http_methods(['GET'])
def api_public_box_detail(request, code):
    _purge_expired_deleted_boxes()
    box = BoxMeta.objects.filter(bin_name=code, deleted_at__isnull=True).first()
    if not box:
        return _json_error('盒子不存在', 404)
    rows = list(StockBin.objects.filter(bin_name=code, goods_qty__gt=0).order_by('goods_code'))
    goods_map = _goods_map({r.goods_code for r in rows})
    return JsonResponse({'ok': True, 'box': _box_summary(box, rows, goods_map)})


@require_http_methods(['GET'])
def api_public_location(request):
    _purge_expired_deleted_boxes()
    location = str(request.GET.get('location') or '').strip()
    if not location:
        return _json_error('缺少库位', 400)
    boxes = list(BoxMeta.objects.filter(location=location, deleted_at__isnull=True).order_by('bin_name'))
    equipment_location = EquipmentLocation.objects.filter(name=location).first()
    equipment_codes = {equipment_location.code} if equipment_location else set()
    if not equipment_codes:
        equipment_codes.add(location)
    equipment_items = list(Equipment.objects.filter(location_code__in=equipment_codes).order_by('code'))
    has_location = BoxLocation.objects.filter(name=location).exists() or equipment_location is not None
    if not boxes and not equipment_items and not has_location:
        return _json_error('没有找到这个库位', 404)
    bins = {b.bin_name for b in boxes}
    rows = list(StockBin.objects.filter(bin_name__in=bins, goods_qty__gt=0))
    goods_map = _goods_map({r.goods_code for r in rows})
    by_bin = {}
    for row in rows:
        by_bin.setdefault(row.bin_name, []).append(row)
    result = [_box_summary(box, by_bin.get(box.bin_name, []), goods_map) for box in boxes]
    return JsonResponse({
        'ok': True,
        'location': location,
        'boxes': result,
        'equipment': [_equipment_dict(item) for item in equipment_items],
    })


@require_http_methods(['GET'])
def api_deleted_boxes(request):
    user, error = _require_auth(request)
    if error:
        return error
    _purge_expired_deleted_boxes()
    now = timezone.now()
    result = []
    for box in BoxMeta.objects.filter(deleted_at__isnull=False).order_by('-deleted_at'):
        rows = list(StockBin.objects.filter(bin_name=box.bin_name, goods_qty__gt=0))
        expires_at = box.deleted_at + timedelta(days=30)
        remaining_days = max(0, math.ceil((expires_at - now).total_seconds() / 86400))
        result.append({
            'bin_name': box.bin_name,
            'location': box.location,
            'deleted_at': box.deleted_at.strftime('%Y-%m-%d %H:%M') if box.deleted_at else '',
            'expires_at': expires_at.strftime('%Y-%m-%d') if box.deleted_at else '',
            'remaining_days': remaining_days,
            'item_count': len(rows),
            'total_qty': sum(r.goods_qty for r in rows),
        })
    return JsonResponse({'ok': True, 'boxes': result})


@csrf_exempt
@require_http_methods(['POST'])
def api_box_restore(request, code):
    user, error = _require_auth(request)
    if error:
        return error
    _purge_expired_deleted_boxes()
    box = BoxMeta.objects.filter(bin_name=code, deleted_at__isnull=False).first()
    if not box:
        return _json_error('没有找到可恢复的盒子', 404)
    box.deleted_at = None
    box.deleted_by = ''
    box.save(update_fields=['deleted_at', 'deleted_by', 'update_time'])
    _record_box_event(box.location, code, 'add', '恢复盒子', user.get_username())
    _log_operation(user.get_username(), '恢复盒子', code, '库位 ' + (box.location or '未填写库位'))
    return JsonResponse({'ok': True, 'bin_name': code, 'message': '盒子已恢复'})


@require_http_methods(['GET'])
def api_box_detail(request, code):
    user, error = _require_auth(request)
    if error:
        return error
    box = BoxMeta.objects.filter(bin_name=code, deleted_at__isnull=True).first()
    if not box:
        return _json_error('盒子不存在', 404)
    rows = list(StockBin.objects.filter(bin_name=code, goods_qty__gt=0).order_by('goods_code'))
    goods_map = _goods_map({r.goods_code for r in rows})
    summary = _box_summary(box, rows, goods_map)
    summary['purchases'] = [
        {
            'id': p.id,
            'goods_code': p.goods_code,
            'goods_desc': p.goods_desc,
            'qty': p.qty,
            'unit_price': str(p.unit_price),
            'total_price': str(p.total_price),
            'supplier': p.supplier,
            'note': p.note,
            'creater': p.creater,
            'purchase_date': p.purchase_date.isoformat() if p.purchase_date else '',
            'create_time': timezone.localtime(p.create_time).strftime('%Y-%m-%d %H:%M') if p.create_time and timezone.is_aware(p.create_time) else (p.create_time.strftime('%Y-%m-%d %H:%M') if p.create_time else ''),
        }
        for p in PurchaseRecord.objects.filter(bin_name=code).order_by('-id')[:30]
    ]
    summary['usages'] = [
        {
            'id': u.id,
            'goods_code': u.goods_code,
            'goods_desc': u.goods_desc,
            'qty': u.qty,
            'action': u.action,
            'action_label': u.get_action_display(),
            'note': u.note,
            'creater': u.creater,
            'create_time': u.create_time.strftime('%Y-%m-%d %H:%M') if u.create_time else '',
        }
        for u in UsageRecord.objects.filter(bin_name=code).order_by('-id')[:30]
    ]
    return JsonResponse({'ok': True, 'box': summary})


@require_http_methods(['GET'])
def api_goods_search(request):
    user, error = _require_auth(request)
    if error:
        return error
    q = str(request.GET.get('q', '')).strip()
    rows = []
    for g in Goods.objects.all().order_by('goods_code'):
        if q and not text_matches(
            q,
            [
                g.goods_code, g.goods_name, g.goods_desc, g.goods_class, g.goods_specs,
                g.goods_shape, g.goods_brand, g.goods_supplier,
                g.goods_supplier_code, g.goods_tolerance, g.goods_power,
                g.goods_unit, g.goods_note,
            ],
            [
                g.goods_desc, g.goods_specs, g.goods_shape, g.goods_tolerance,
                g.goods_power, g.goods_note, g.goods_supplier_code,
            ],
        ):
            continue
        rows.append(g)
        if len(rows) >= 200:
            break
    return JsonResponse({
        'ok': True,
        'goods': [
            {
                'goods_code': g.goods_code,
                'name': g.goods_name,
                'goods_desc': g.goods_desc,
                'category': g.goods_class,
                'parameter': g.goods_specs,
                'package': g.goods_shape,
                'tolerance': g.goods_tolerance,
                'power': g.goods_power,
                'brand': g.goods_brand,
                'supplier': g.goods_supplier,
                'supplier_code': g.goods_supplier_code,
                'note': g.goods_note,
                'unit': g.goods_unit,
                'cost': str(g.goods_cost),
                'price': str(g.goods_price),
            }
            for g in rows
        ],
    })


@csrf_exempt
@require_http_methods(['POST', 'PUT', 'PATCH'])
def api_goods_update(request):
    user, error = _require_auth(request)
    if error:
        return error
    data = _body(request)
    old_code = str(data.get('old_code') or data.get('goods_code') or '').strip()
    if not old_code:
        return _json_error('请选择要编辑的元件')
    goods = Goods.objects.filter(goods_code=old_code).first()
    stock_exists = StockBin.objects.filter(goods_code=old_code).exists()
    if not goods and not stock_exists:
        return _json_error('元件不存在', 404)

    new_code = str(data.get('new_code') or old_code).strip()
    if not new_code:
        return _json_error('型号不能为空')
    if new_code != old_code:
        if Goods.objects.filter(goods_code=new_code).exists() or StockBin.objects.filter(goods_code=new_code).exists():
            return _json_error('新型号已经存在', 409)

    desc = str(data.get('goods_desc') if 'goods_desc' in data else (goods.goods_desc if goods else '') or '').strip()
    name = str(data.get('name') if 'name' in data else (goods.goods_name if goods else '') or '').strip()
    with transaction.atomic():
        if goods is None:
            goods = Goods(goods_code=old_code, goods_name=name, goods_desc=desc, creater=user.get_username())
        if new_code != old_code:
            goods.goods_code = new_code
        if 'name' in data:
            goods.goods_name = name
        if 'goods_desc' in data:
            goods.goods_desc = desc
        if 'category' in data:
            goods.goods_class = str(data.get('category') or '').strip()
        if 'parameter' in data:
            goods.goods_specs = str(data.get('parameter') or '').strip()
        if 'package' in data:
            goods.goods_shape = str(data.get('package') or '').strip()
        if 'tolerance' in data:
            goods.goods_tolerance = str(data.get('tolerance') or '').strip()
        if 'power' in data:
            goods.goods_power = str(data.get('power') or '').strip()
        if 'brand' in data:
            goods.goods_brand = str(data.get('brand') or '').strip()
        if 'supplier' in data:
            goods.goods_supplier = str(data.get('supplier') or '').strip()
        if 'supplier_code' in data:
            goods.goods_supplier_code = str(data.get('supplier_code') or '').strip()
        if 'note' in data:
            goods.goods_note = str(data.get('note') or '')
        if 'unit' in data:
            goods.goods_unit = str(data.get('unit') or '个').strip() or '个'
        if 'safety_stock' in data:
            try:
                goods.safety_stock = max(0, int(data.get('safety_stock') or 0))
            except Exception:
                pass
        goods.save()

        if new_code != old_code:
            StockBin.objects.filter(goods_code=old_code).update(goods_code=new_code)
            PurchaseRecord.objects.filter(goods_code=old_code).update(goods_code=new_code)
            UsageRecord.objects.filter(goods_code=old_code).update(goods_code=new_code)

        new_desc = goods.goods_desc
        StockBin.objects.filter(goods_code=new_code).update(goods_desc=new_desc)

    _log_operation(user.get_username(), '编辑元件', new_code, old_code + ' → ' + new_code if old_code != new_code else '修改元件信息')
    return JsonResponse({
        'ok': True,
        'goods': {
            'goods_code': goods.goods_code,
            'name': goods.goods_name,
            'goods_desc': goods.goods_desc,
            'category': goods.goods_class,
            'parameter': goods.goods_specs,
            'package': goods.goods_shape,
            'tolerance': goods.goods_tolerance,
            'power': goods.goods_power,
            'brand': goods.goods_brand,
            'supplier': goods.goods_supplier,
            'supplier_code': goods.goods_supplier_code,
            'note': goods.goods_note,
            'unit': goods.goods_unit,
            'safety_stock': goods.safety_stock,
        },
    })


@require_http_methods(['GET'])
def api_items_search(request):
    user, error = _require_auth(request)
    if error:
        return error
    q = str(request.GET.get('q', '')).strip()
    _purge_expired_deleted_boxes()
    active_boxes = list(BoxMeta.objects.filter(deleted_at__isnull=True))
    active_bin_names = {b.bin_name for b in active_boxes}
    box_locations = {b.bin_name: b.location for b in active_boxes}
    qs = StockBin.objects.filter(goods_qty__gt=0)
    goods_map = {g.goods_code: g for g in Goods.objects.all()}
    query_variants = [(variant, normalize_text(variant)) for variant in _search_query_variants(q)] if q else []
    grouped = {}
    for row in qs:
        if row.bin_name not in active_bin_names:
            continue
        g = goods_map.get(row.goods_code)
        if q:
            note_text = getattr(g, 'goods_note', '') if g else ''
            searchable = normalize_text(' '.join([
                row.goods_code,
                getattr(g, 'goods_name', '') if g else '',
                note_text,
            ]))
            matched = False
            for variant, variant_norm in query_variants:
                if is_value_query(variant):
                    hit = text_matches(variant, [note_text], [note_text])
                    if not hit and len(variant.strip()) >= 4:
                        hit = variant_norm in searchable
                else:
                    hit = variant_norm in searchable
                if hit:
                    matched = True
                    break
            if not matched:
                continue
        key = (row.goods_code, row.bin_name)
        item = grouped.setdefault(key, {
            'goods_code': row.goods_code,
            'name': getattr(g, 'goods_name', '') if g else '',
            'goods_desc': row.goods_desc,
            'type': getattr(g, 'goods_class', '') if g else '',
            'parameter': getattr(g, 'goods_specs', '') if g else '',
            'package': getattr(g, 'goods_shape', '') if g else '',
            'note': getattr(g, 'goods_note', '') if g else '',
            'bin_name': row.bin_name,
            'location': box_locations.get(row.bin_name, ''),
            'qty': 0,
        })
        item['qty'] += row.goods_qty
    items = sorted(grouped.values(), key=lambda x: (x['goods_code'], x['bin_name']))
    return JsonResponse({'ok': True, 'items': items})


@csrf_exempt
@require_http_methods(['POST'])
def api_purchase(request):
    user, error = _require_auth(request)
    if error:
        return error
    data = _body(request)
    code = str(data.get('goods_code') or '').strip()
    bin_name = str(data.get('bin_name') or '').strip()
    if not code:
        return _json_error('请输入型号')
    if not bin_name:
        return _json_error('请选择大盒子/库位')
    try:
        qty = int(data.get('qty') or 0)
    except Exception:
        return _json_error('数量格式不正确')
    if qty <= 0:
        return _json_error('数量必须大于 0')
    if BoxMeta.objects.filter(bin_name=bin_name, deleted_at__isnull=False).exists():
        return _json_error('这个盒子在删除记录中，请先恢复后再入库', 400)
    total = _decimal(data.get('total_price', 0))
    unit = _decimal(data.get('unit_price', 0))
    if total <= 0 and unit > 0:
        total = unit * qty
    if total < 0:
        return _json_error('价格不能为负数')
    if total > 0:
        unit = total / qty
    supplier = str(data.get('supplier') or '').strip()
    name = str(data.get('name') or '').strip()
    desc = str(data.get('goods_desc') or '').strip()
    category = str(data.get('category') or '').strip()
    parameter = str(data.get('parameter') or '').strip()
    package = str(data.get('package') or '').strip()
    brand = str(data.get('brand') or supplier or '未指定').strip()
    unit_name = str(data.get('unit') or '个').strip() or '个'
    purchase_date = _parse_date(data.get('purchase_date')) or timezone.now().date()
    note = str(data.get('note') or '').strip()
    combined_note = ' · '.join(dict.fromkeys(
        value for value in [desc, category, parameter, package] if value
    ))

    with transaction.atomic():
        box_existed = BoxMeta.objects.filter(bin_name=bin_name).exists()
        box = _ensure_bin(bin_name, user.get_username())
        if not box_existed:
            _record_box_event(box.location, bin_name, 'add', '采购入库创建盒子', user.get_username())
        goods = Goods.objects.filter(goods_code=code).first()
        if not goods:
            goods = Goods.objects.create(
                goods_code=code,
                goods_name=name or category or '',
                goods_desc=desc,
                goods_note=note or combined_note,
                goods_supplier=supplier or '未指定',
                goods_unit=unit_name,
                goods_class=category or '电子元件',
                goods_brand=brand,
                goods_shape=package or '未指定',
                goods_specs=parameter,
                safety_stock=10,
                goods_cost=unit,
                goods_price=unit,
                creater=user.get_username(),
            )
        else:
            if name:
                goods.goods_name = name
            elif category and not goods.goods_name:
                goods.goods_name = category
            if desc and data.get('goods_desc'):
                goods.goods_desc = desc
            if note:
                goods.goods_note = note
            if supplier:
                goods.goods_supplier = supplier
            if category:
                goods.goods_class = category
            if parameter:
                goods.goods_specs = parameter
            if package:
                goods.goods_shape = package
            if brand:
                goods.goods_brand = brand
            if unit_name and data.get('unit'):
                goods.goods_unit = unit_name
            if total > 0:
                goods.goods_cost = unit
                goods.goods_price = unit
            goods.save()

        stock_bin = StockBin.objects.filter(bin_name=bin_name, goods_code=code).first()
        if stock_bin:
            stock_bin.goods_qty += qty
            stock_bin.goods_desc = goods.goods_desc
            stock_bin.save()
        else:
            StockBin.objects.create(
                bin_name=bin_name,
                goods_code=code,
                goods_desc=goods.goods_desc,
                goods_qty=qty,
            )
        PurchaseRecord.objects.create(
            goods_code=code,
            goods_desc=goods.goods_desc,
            supplier=supplier,
            qty=qty,
            unit_price=unit,
            total_price=total,
            bin_name=bin_name,
            purchase_date=purchase_date,
            note=note,
            creater=user.get_username(),
        )


    rows = list(StockBin.objects.filter(bin_name=bin_name, goods_qty__gt=0).order_by('goods_code'))
    goods_map = _goods_map({r.goods_code for r in rows})
    _log_operation(user.get_username(), '元件入库', code, bin_name + ' × ' + str(qty))
    return JsonResponse({'ok': True, 'box': _box_summary(box, rows, goods_map), 'goods': {'goods_code': goods.goods_code, 'name': goods.goods_name, 'goods_desc': goods.goods_desc}})


@csrf_exempt
@require_http_methods(['POST'])
def api_consume(request):
    user, error = _require_auth(request)
    if error:
        return error
    data = _body(request)
    code = str(data.get('goods_code') or '').strip()
    bin_name = str(data.get('bin_name') or '').strip()
    try:
        qty = int(data.get('qty') or 0)
    except Exception:
        return _json_error('数量格式不正确')
    if not code or not bin_name:
        return _json_error('请选择元件和盒子')
    if qty <= 0:
        return _json_error('数量必须大于 0')
    with transaction.atomic():
        row = StockBin.objects.filter(bin_name=bin_name, goods_code=code).first()
        if not row or row.goods_qty < qty:
            return _json_error('盒内数量不足', 400)
        row.goods_qty -= qty
        goods_desc = row.goods_desc
        if row.goods_qty <= 0:
            row.delete()
        else:
            row.save(update_fields=['goods_qty'])
        UsageRecord.objects.create(
            action='take',
            goods_code=code,
            goods_desc=goods_desc,
            qty=qty,
            bin_name=bin_name,
            note=str(data.get('note') or '').strip(),
            creater=user.get_username(),
        )
    _log_operation(user.get_username(), '元件取用', code, bin_name + ' × ' + str(qty))
    return JsonResponse({'ok': True, 'goods_code': code, 'qty_used': qty})


@csrf_exempt
@require_http_methods(['POST'])
def api_move(request):
    user, error = _require_auth(request)
    if error:
        return error
    data = _body(request)
    code = str(data.get('goods_code') or '').strip()
    from_bin = str(data.get('from_bin') or '').strip()
    to_bin = str(data.get('to_bin') or '').strip()
    try:
        qty = int(data.get('qty') or 0)
    except Exception:
        return _json_error('数量格式不正确')
    if not code or not from_bin or not to_bin:
        return _json_error('请选择元件和源/目标盒子')
    if qty <= 0:
        return _json_error('数量必须大于 0')
    if from_bin == to_bin:
        return _json_error('源盒子和目标盒子不能相同')
    if not BoxMeta.objects.filter(bin_name=from_bin, deleted_at__isnull=True).exists():
        return _json_error('源盒子不存在或已删除', 404)
    if not BoxMeta.objects.filter(bin_name=to_bin, deleted_at__isnull=True).exists():
        return _json_error('目标盒子不存在', 404)
    with transaction.atomic():
        row = StockBin.objects.filter(bin_name=from_bin, goods_code=code).first()
        if not row or row.goods_qty < qty:
            return _json_error('源盒子库存不足', 400)
        goods_desc = row.goods_desc
        row.goods_qty -= qty
        if row.goods_qty <= 0:
            row.delete()
        else:
            row.save(update_fields=['goods_qty'])
        dest = StockBin.objects.filter(bin_name=to_bin, goods_code=code).first()
        if dest:
            dest.goods_qty += qty
            dest.save(update_fields=['goods_qty'])
        else:
            StockBin.objects.create(
                bin_name=to_bin,
                goods_code=code,
                goods_desc=goods_desc,
                goods_qty=qty,
            )
        UsageRecord.objects.create(
            action='move_out',
            goods_code=code,
            goods_desc=goods_desc,
            qty=qty,
            bin_name=from_bin,
            note='移到 ' + to_bin,
            creater=user.get_username(),
        )
        UsageRecord.objects.create(
            action='move_in',
            goods_code=code,
            goods_desc=goods_desc,
            qty=qty,
            bin_name=to_bin,
            note='从 ' + from_bin + ' 移入',
            creater=user.get_username(),
        )
    _log_operation(user.get_username(), '元件移动', code, from_bin + ' → ' + to_bin + ' × ' + str(qty))
    return JsonResponse({'ok': True})


@csrf_exempt
@require_http_methods(['POST'])
def api_move_all(request):
    user, error = _require_auth(request)
    if error:
        return error
    data = _body(request)
    from_bin = str(data.get('from_bin') or '').strip()
    to_bin = str(data.get('to_bin') or '').strip()
    if not from_bin or not to_bin:
        return _json_error('请选择源盒子和目标盒子')
    if from_bin == to_bin:
        return _json_error('源盒子和目标盒子不能相同')
    if not BoxMeta.objects.filter(bin_name=from_bin, deleted_at__isnull=True).exists():
        return _json_error('源盒子不存在或已删除', 404)
    if not BoxMeta.objects.filter(bin_name=to_bin, deleted_at__isnull=True).exists():
        return _json_error('目标盒子不存在', 404)
    rows = list(StockBin.objects.filter(bin_name=from_bin, goods_qty__gt=0))
    if not rows:
        return _json_error('源盒子里没有元件')
    moved_types = len(rows)
    moved_qty = sum(r.goods_qty for r in rows)
    with transaction.atomic():
        for row in rows:
            dest = StockBin.objects.filter(bin_name=to_bin, goods_code=row.goods_code).first()
            if dest:
                dest.goods_qty += row.goods_qty
                dest.goods_desc = row.goods_desc
                dest.save(update_fields=['goods_qty', 'goods_desc'])
            else:
                StockBin.objects.create(
                    bin_name=to_bin,
                    goods_code=row.goods_code,
                    goods_desc=row.goods_desc,
                    goods_qty=row.goods_qty,
                )
            UsageRecord.objects.create(
                action='move_out',
                goods_code=row.goods_code,
                goods_desc=row.goods_desc,
                qty=row.goods_qty,
                bin_name=from_bin,
                note='移到 ' + to_bin,
                creater=user.get_username(),
            )
            UsageRecord.objects.create(
                action='move_in',
                goods_code=row.goods_code,
                goods_desc=row.goods_desc,
                qty=row.goods_qty,
                bin_name=to_bin,
                note='从 ' + from_bin + ' 移入',
                creater=user.get_username(),
            )
            row.delete()
    _log_operation(user.get_username(), '大批量转移', from_bin + ' → ' + to_bin, str(moved_types) + ' 种 / ' + str(moved_qty) + ' 个')
    return JsonResponse({'ok': True, 'moved_types': moved_types, 'moved_qty': moved_qty})


_EQUIPMENT_IMAGE_TYPES = {
    'image/jpeg': 'jpg',
    'image/jpg': 'jpg',
    'image/png': 'png',
    'image/webp': 'webp',
    'image/gif': 'gif',
}


def _case_variants(value):
    base = str(value or '').strip()
    if not base:
        return []
    variants = [base]
    lower = ''.join(ch.lower() if ch.isascii() else ch for ch in base)
    upper = ''.join(ch.upper() if ch.isascii() else ch for ch in base)
    for variant in (lower, upper):
        if variant not in variants:
            variants.append(variant)
    return variants


def _parse_unit_aliases(raw):
    text = str(raw or '').replace('，', ',').replace('；', ';').replace('、', ',')
    aliases = []
    for part in re.split(r'[,;\s]+', text):
        alias = part.strip()
        for variant in _case_variants(alias):
            if variant and variant not in aliases:
                aliases.append(variant)
    return aliases


def _unit_dict(item):
    aliases = _parse_unit_aliases(item.aliases)
    for variant in _case_variants(item.unit):
        if variant != item.unit and variant not in aliases:
            aliases.append(variant)
    return {
        'id': item.id,
        'category': item.category,
        'unit': item.unit,
        'aliases': ', '.join(aliases),
        'alias_list': aliases,
        'sort_order': item.sort_order,
    }


def _search_query_variants(q):
    variants = [q]
    seen = {normalize_text(q)}
    query_norm = normalize_text(q)
    entries = []
    for item in UnitStandard.objects.all():
        for alias in _parse_unit_aliases(item.aliases):
            entries.append((alias, item.unit))
    entries.sort(key=lambda pair: len(pair[0]), reverse=True)
    for alias, unit in entries:
        alias_norm = normalize_text(alias)
        if not alias_norm or alias_norm not in query_norm:
            continue
        candidate = re.sub(re.escape(alias), lambda _match, value=unit: value, q, flags=re.IGNORECASE)
        candidate_norm = normalize_text(candidate)
        if candidate and candidate_norm not in seen:
            seen.add(candidate_norm)
            variants.append(candidate)
    return variants


def _equipment_image_payload(data):
    data = str(data or '').strip()
    if not data:
        return None
    if not data.startswith('data:image/') or ';base64,' not in data:
        raise ValueError('图片格式不正确')
    header, encoded = data.split(',', 1)
    mime = header[5:].split(';', 1)[0].lower()
    ext = _EQUIPMENT_IMAGE_TYPES.get(mime)
    if not ext:
        raise ValueError('只支持 JPG、PNG、WEBP、GIF 图片')
    try:
        raw = base64.b64decode(encoded, validate=True)
    except Exception:
        raise ValueError('图片数据解析失败')
    if len(raw) > 5 * 1024 * 1024:
        raise ValueError('图片不能超过 5MB')
    try:
        with Image.open(io.BytesIO(raw)) as image:
            image.verify()
    except Exception:
        raise ValueError('图片文件已损坏或格式不正确')
    return raw, ext


def _apply_equipment_image(item, image_data):
    payload = _equipment_image_payload(image_data)
    if not payload:
        return
    raw, ext = payload
    if item.image:
        item.image.delete(save=False)
    name = 'equipment_' + uuid.uuid4().hex + '.' + ext
    item.image.save(name, ContentFile(raw), save=False)


def _remove_equipment_image(item):
    if item.image:
        item.image.delete(save=False)
    item.image = None


def _equipment_dict(item):
    return {
        'id': item.id,
        'code': item.code,
        'name': item.name,
        'image_url': item.image.url if item.image else '',
        'equip_type': item.equip_type,
        'brand': item.brand,
        'model': item.model,
        'serial': item.serial,
        'location_code': item.location_code,
        'status': item.status,
        'status_label': item.get_status_display(),
        'borrower': item.borrower,
        'purchase_date': item.purchase_date.isoformat() if item.purchase_date else '',
        'price': str(item.price),
        'warranty_until': item.warranty_until.isoformat() if item.warranty_until else '',
        'calibration_until': item.calibration_until.isoformat() if item.calibration_until else '',
        'note': item.note,
    }


def _location_dict(item):
    return {'id': item.id, 'code': item.code, 'name': item.name, 'note': item.note}


@require_http_methods(['GET', 'POST'])
@csrf_exempt
def api_equipment_locations(request):
    user, error = _require_auth(request)
    if error:
        return error
    if request.method == 'GET':
        rows = EquipmentLocation.objects.all().order_by('code')
        return JsonResponse({'ok': True, 'locations': [_location_dict(x) for x in rows]})
    data = _body(request)
    code = str(data.get('code') or '').strip()
    name = str(data.get('name') or '').strip()
    if not name:
        return _json_error('设备库位名称不能为空')
    if EquipmentLocation.objects.filter(name=name).exists():
        return _json_error('设备库位名称已存在', 409)
    if not code:
        number = 1
        while EquipmentLocation.objects.filter(code=f'LOC-{number:04d}').exists():
            number += 1
        code = f'LOC-{number:04d}'
    if EquipmentLocation.objects.filter(code=code).exists():
        return _json_error('设备库位编码已存在', 409)
    item = EquipmentLocation.objects.create(code=code, name=name, note=str(data.get('note') or ''), creater=user.get_username())
    return JsonResponse({'ok': True, 'location': _location_dict(item)})


@csrf_exempt
@require_http_methods(['PUT', 'PATCH', 'DELETE'])
def api_equipment_location_detail(request, pk):
    user, error = _require_auth(request)
    if error:
        return error
    item = EquipmentLocation.objects.filter(id=pk).first()
    if not item:
        return _json_error('设备库位不存在', 404)
    if request.method == 'DELETE':
        if Equipment.objects.filter(location_code=item.code).exists():
            return _json_error('这个设备库位里还有设备，不能删除')
        item.delete()
        return JsonResponse({'ok': True})
    data = _body(request)
    new_code = str(data.get('code') or '').strip()
    if new_code and new_code != item.code and EquipmentLocation.objects.filter(code=new_code).exists():
        return _json_error('设备库位编码已存在', 409)
    if new_code:
        item.code = new_code
    if data.get('name'):
        new_name = str(data['name']).strip()
        if EquipmentLocation.objects.filter(name=new_name).exclude(pk=item.pk).exists():
            return _json_error('设备库位名称已存在', 409)
        item.name = new_name
    if 'note' in data:
        item.note = str(data['note'] or '')
    item.save()
    return JsonResponse({'ok': True, 'location': _location_dict(item)})


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def api_units(request):
    user, error = _require_auth(request)
    if error:
        return error
    if request.method == 'GET':
        rows = UnitStandard.objects.all()
        return JsonResponse({'ok': True, 'units': [_unit_dict(item) for item in rows]})
    data = _body(request)
    unit = str(data.get('unit') or '').strip()
    if not unit:
        return _json_error('请输入标准单位')
    if UnitStandard.objects.filter(unit__iexact=unit).exists():
        return _json_error('这个标准单位已经存在', 409)
    category = str(data.get('category') or '').strip() or '其他'
    aliases = ', '.join(_parse_unit_aliases(data.get('aliases')))
    last = UnitStandard.objects.order_by('-sort_order').first()
    sort_order = (last.sort_order if last else 0) + 1
    item = UnitStandard.objects.create(
        category=category,
        unit=unit,
        aliases=aliases,
        sort_order=sort_order,
        creater=user.get_username(),
    )
    _log_operation(user.get_username(), '备案单位', unit, '别名：' + (aliases or '无'))
    return JsonResponse({'ok': True, 'unit': _unit_dict(item)})


@csrf_exempt
@require_http_methods(['PUT', 'PATCH', 'DELETE'])
def api_unit_detail(request, pk):
    user, error = _require_auth(request)
    if error:
        return error
    item = UnitStandard.objects.filter(id=pk).first()
    if not item:
        return _json_error('单位不存在', 404)
    if request.method == 'DELETE':
        item.delete()
        _log_operation(user.get_username(), '删除单位', item.unit)
        return JsonResponse({'ok': True})
    data = _body(request)
    if 'unit' in data:
        new_unit = str(data.get('unit') or '').strip()
        if not new_unit:
            return _json_error('请输入标准单位')
        if UnitStandard.objects.filter(unit__iexact=new_unit).exclude(pk=item.pk).exists():
            return _json_error('这个标准单位已经存在', 409)
        item.unit = new_unit
    if 'category' in data:
        item.category = str(data.get('category') or '').strip() or '其他'
    if 'aliases' in data:
        item.aliases = ', '.join(_parse_unit_aliases(data.get('aliases')))
    item.save()
    _log_operation(user.get_username(), '修改单位备案', item.unit, '别名：' + (item.aliases or '无'))
    return JsonResponse({'ok': True, 'unit': _unit_dict(item)})


@require_http_methods(['GET', 'POST'])
@csrf_exempt
def api_equipment(request):
    user, error = _require_auth(request)
    if error:
        return error
    if request.method == 'GET':
        qs = Equipment.objects.all()
        q = str(request.GET.get('q', '')).strip()
        if q:
            qs = qs.filter(Q(code__icontains=q) | Q(name__icontains=q) | Q(model__icontains=q) | Q(serial__icontains=q) | Q(brand__icontains=q))
        location = str(request.GET.get('location', '')).strip()
        if location:
            qs = qs.filter(location_code=location)
        status = str(request.GET.get('status', '')).strip()
        if status:
            qs = qs.filter(status=status)
        return JsonResponse({'ok': True, 'equipment': [_equipment_dict(x) for x in qs.order_by('code')]})
    data = _body(request)
    code = str(data.get('code') or '').strip()
    name = str(data.get('name') or '').strip()
    if not name:
        return _json_error('设备名称不能为空')
    if not code:
        last = Equipment.objects.order_by('-id').first()
        code = f'EQ-{str((last.id if last else 0) + 1).zfill(4)}'
    if Equipment.objects.filter(code=code).exists():
        return _json_error('设备编号已存在', 409)
    item = Equipment(
        code=code,
        name=name,
        equip_type=str(data.get('equip_type') or ''),
        brand=str(data.get('brand') or ''),
        model=str(data.get('model') or ''),
        serial=str(data.get('serial') or ''),
        location_code=str(data.get('location_code') or ''),
        status=str(data.get('status') or 'in_use'),
        borrower=str(data.get('borrower') or ''),
        purchase_date=_parse_date(data.get('purchase_date')) or timezone.now().date(),
        price=_decimal(data.get('price', 0)),
        warranty_until=_parse_date(data.get('warranty_until')),
        calibration_until=_parse_date(data.get('calibration_until')),
        note=str(data.get('note') or ''),
        creater=user.get_username(),
    )
    if data.get('image_data'):
        try:
            _apply_equipment_image(item, data.get('image_data'))
        except ValueError as exc:
            return _json_error(str(exc))
    item.save()
    return JsonResponse({'ok': True, 'equipment': _equipment_dict(item)})


@csrf_exempt
@require_http_methods(['PUT', 'PATCH', 'DELETE'])
def api_equipment_detail(request, pk):
    user, error = _require_auth(request)
    if error:
        return error
    item = Equipment.objects.filter(id=pk).first()
    if not item:
        return _json_error('设备不存在', 404)
    if request.method == 'DELETE':
        _remove_equipment_image(item)
        item.delete()
        return JsonResponse({'ok': True})
    data = _body(request)
    if 'code' in data:
        new_code = str(data.get('code') or '').strip()
        if not new_code:
            return _json_error('设备编号不能为空')
        if Equipment.objects.filter(code=new_code).exclude(pk=item.pk).exists():
            return _json_error('设备编号已存在', 409)
        item.code = new_code
    if 'name' in data and not str(data.get('name') or '').strip():
        return _json_error('设备名称不能为空')
    for field in ['name', 'equip_type', 'brand', 'model', 'serial', 'location_code', 'status', 'borrower', 'note']:
        if field in data:
            setattr(item, field, str(data.get(field) or ''))
    if 'purchase_date' in data:
        item.purchase_date = _parse_date(data.get('purchase_date'))
    if 'warranty_until' in data:
        item.warranty_until = _parse_date(data.get('warranty_until'))
    if 'calibration_until' in data:
        item.calibration_until = _parse_date(data.get('calibration_until'))
    if 'price' in data:
        item.price = _decimal(data.get('price', 0))
    if data.get('image_data'):
        try:
            _apply_equipment_image(item, data.get('image_data'))
        except ValueError as exc:
            return _json_error(str(exc))
    elif data.get('remove_image'):
        _remove_equipment_image(item)
    item.save()
    return JsonResponse({'ok': True, 'equipment': _equipment_dict(item)})


@require_http_methods(['GET'])
def download_apk(request):
    user, error = _require_auth(request)
    if error:
        return error
    path = os.path.join(str(settings.BASE_DIR), 'boxui', 'app', 'BoxPrint.apk')
    if not os.path.exists(path):
        return HttpResponse('安卓打印 App 尚未生成', status=404)
    return FileResponse(open(path, 'rb'), as_attachment=True, filename='BoxPrint.apk', content_type='application/vnd.android.package-archive')


@require_http_methods(['GET'])
def box_label(request, code):
    user, error = _require_auth(request)
    if error:
        return error
    box = BoxMeta.objects.filter(bin_name=code).first()
    if not box:
        return HttpResponse('盒子不存在', status=404)
    return render(request, 'boxui/label.html', {
        'box': box,
        'qr_url': f'/box/api/qr/{code}.svg',
    })


def _location_url(request, location):
    host = request.get_host()
    public_host = _public_host()
    if public_host:
        host = public_host
    elif host.startswith('127.0.0.1') or host.startswith('localhost'):
        port = request.get_port()
        host = f'{_lan_ip()}:{port}'
    return f'http://{host}/box/?location={quote(location, safe="")}'


def _label_url(request, code):
    host = request.get_host()
    public_host = _public_host()
    if public_host:
        host = public_host
    elif host.startswith('127.0.0.1') or host.startswith('localhost'):
        port = request.get_port()
        host = f'{_lan_ip()}:{port}'
    return f'http://{host}/box/?box={quote(code)}'


def _equipment_url(request, code):
    host = request.get_host()
    public_host = _public_host()
    if public_host:
        host = public_host
    elif host.startswith('127.0.0.1') or host.startswith('localhost'):
        port = request.get_port()
        host = f'{_lan_ip()}:{port}'
    return f'http://{host}/box/?equipment={quote(code, safe="")}'


@csrf_exempt
@require_http_methods(['POST'])
def api_print_location(request):
    user, error = _require_auth(request)
    if error:
        return error
    data = _body(request)
    location = str(data.get('location') or '').strip()
    if not location:
        return _json_error('缺少库位')
    if not BoxLocation.objects.filter(name=location).exists() and not BoxMeta.objects.filter(location=location, deleted_at__isnull=True).exists():
        return _json_error('没有找到这个库位', 404)
    try:
        print_label(_location_url(request, location), location, caption='扫码查看库位元件')
        _log_operation(user.get_username(), '打印库位码', location)
        return JsonResponse({'ok': True, 'message': '库位二维码已发送到打印机', 'location': location, 'printer': PRINTER_NAME})
    except Exception as exc:
        return _json_error('打印失败：' + str(exc), 500)


@csrf_exempt
@require_http_methods(['POST'])
def api_print(request):
    user, error = _require_auth(request)
    if error:
        return error
    data = _body(request)
    code = str(data.get('bin_name') or data.get('code') or '').strip()
    if not code:
        return _json_error('请选择要打印的盒子')
    if not BoxMeta.objects.filter(bin_name=code).exists():
        return _json_error('盒子不存在', 404)
    try:
        url = _label_url(request, code)
        print_label(url, code, caption='扫码查看盒内元件')
        _log_operation(user.get_username(), '打印盒子码', code)
        return JsonResponse({'ok': True, 'message': '已发送到打印机', 'bin_name': code, 'printer': PRINTER_NAME})
    except Exception as exc:
        return _json_error('打印失败：' + str(exc), 500)


@csrf_exempt
@require_http_methods(['POST'])
def api_print_equipment(request):
    user, error = _require_auth(request)
    if error:
        return error
    data = _body(request)
    code = str(data.get('code') or '').strip()
    if not code:
        return _json_error('缺少设备编号')
    item = Equipment.objects.filter(code=code).first()
    if not item:
        return _json_error('设备不存在', 404)
    layout = str(data.get('layout') or 'normal')
    if layout not in ('normal', 'rope'):
        return _json_error('打印标签类型不正确')
    try:
        url = _equipment_url(request, item.code)
        if layout == 'rope':
            print_label(
                url,
                item.name,
                layout='rope',
                device_name=item.name,
            )
            message = '设备绳用双联标签已发送到打印机'
        else:
            print_label(url, item.name, caption='扫码查看设备信息')
            message = '设备二维码已发送到打印机'
        _log_operation(user.get_username(), '打印设备码', item.code)
        return JsonResponse({'ok': True, 'message': message, 'code': item.code, 'printer': PRINTER_NAME, 'layout': layout})
    except Exception as exc:
        return _json_error('打印失败：' + str(exc), 500)


@require_http_methods(['GET'])
def api_equipment_qr(request, code):
    item = Equipment.objects.filter(code=code).first()
    if not item:
        return _json_error('设备不存在', 404)
    img = qrcode.make(_equipment_url(request, item.code), image_factory=qrcode.image.svg.SvgPathImage)
    return HttpResponse(img.to_string(), content_type='image/svg+xml')


@require_http_methods(['GET'])
def api_qr_location(request):
    location = str(request.GET.get('location') or '').strip()
    if not location:
        return _json_error('缺少库位', 400)
    img = qrcode.make(_location_url(request, location), image_factory=qrcode.image.svg.SvgPathImage)
    return HttpResponse(img.to_string(), content_type='image/svg+xml')


@require_http_methods(['GET'])
def api_qr(request, code):
    img = qrcode.make(_label_url(request, code), image_factory=qrcode.image.svg.SvgPathImage)
    return HttpResponse(img.to_string(), content_type='image/svg+xml')

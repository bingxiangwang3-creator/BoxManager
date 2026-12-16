# 元件盒子 BoxManager

<p align="center">
  <img src="assets/boxmanager-icon-256.png" width="160" alt="BoxManager">
</p>

局域网内的电子元器件、盒子和设备库存管理系统，面向手机浏览器和微信内置浏览器使用。

## 功能

- 库位 → 盒子 → 元器件三级库存
- 元件采购入库、取用、移动、编辑
- 盒子二维码、库位二维码、设备二维码
- 设备台账、设备库位、设备图片和状态
- 单位标准库，支持单位别名搜索（如 `千欧`、`km` → `kΩ`）
- 按参数值搜索元件，支持 `1kΩ` 搜索 `1000`
- 独立账目：手动添加购买记录、购买人筛选、日期筛选、合计总额
- 账目导出 CSV
- 账号绑定设备，一个账号可绑定多台设备
- 游客自动进入，管理员密码登录
- 电脑端通过 BLE 直接打印 GB20 标签
- 设备可选普通标签或绳用双联标签

## 技术栈

| 部分 | 使用 |
|---|---|
| 后端 | Python 3.10、Django 4.1.2 |
| 数据库 | SQLite |
| Web 服务 | Waitress 3.0.2 |
| 前端 | HTML、CSS、原生 JavaScript（无前端构建） |
| 二维码 | qrcode 7.4.2 |
| 图片和标签 | Pillow 12.3.0 |
| 蓝牙打印 | bleak 3.1.0 |
| 运行环境 | Windows（蓝牙打印需要本机蓝牙） |

## 快速开始（Windows）

要求：

- Windows 10/11 64 位
- Python 3.10 64 位
- 打印功能需要电脑带蓝牙，且 GB20 打印机在蓝牙范围内

在项目目录执行：

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\start-boxmanager.ps1
```

浏览器打开：

```text
http://127.0.0.1:8008/box/
```

手机访问：

```text
http://电脑局域网IP:8008/box/
```

项目自带一份清理后的 `db.sqlite3`：

- 仅保留 `admin` 账号和单位库；
- 默认管理员：`admin / admin`；
- 正式使用前建议修改密码：

```powershell
.\.venv\Scripts\python.exe manage.py changepassword admin
```

如果删除了 `db.sqlite3`，可以重新执行数据库迁移；单位库会由迁移自动写入，但需要自行创建管理员账号。

## 目录结构

```text
boxmanager/                Django 项目配置
boxui/                     业务 App
  models.py                数据模型
  views.py                 页面和 JSON API
  urls.py                  URL 路由
  ble_printer.py           GB20 蓝牙标签打印
  electrical_search.py     阻容感参数和单位搜索
  backup.py                SQLite 备份
  templates/boxui/         页面模板
  migrations/              数据库迁移
  app/BoxPrint.apk         安卓打印 App 备用文件
start-boxmanager.ps1       启动 Waitress
stop-boxmanager.ps1        停止服务
requirements.txt           Python 依赖
db.sqlite3                 清理后的数据库
media/                     设备图片目录
assets/                    图标、各尺寸 PNG 和 favicon.ico
```

## 局域网和二维码

- 手机和电脑必须在同一个局域网；
- 二维码里保存的是当前局域网访问地址；
- 服务器 IP 改变后，需要重新打印二维码；
- `start-boxmanager.ps1` 会自动把当前局域网地址写入 `lan_host.txt`；
- 建议给服务器设置固定 IP。

## 标签打印

打印由运行 Django 的 Windows 电脑通过 BLE 直接连接 GB20 完成，不经过 Windows 打印队列。

- 普通标签：横向 `40mm × 30mm`（宽 40、高 30）
- 设备专用绳用双联标签：`PT5-25X38+40` 线缆标签，25×38mm 主标签分成左右两半，两半都打印二维码和设备名称；设备名称竖排，左右朝向相反；下方 40mm 尾巴留白
- 内容：名称/编号 + 二维码 + 扫码说明
- 设备标签底部说明：`扫码查看设备信息`
- 打印时需要 GB20 开机，且手机璞趣小程序不能占用打印机蓝牙
- BLE 服务：`AE30`
- 写特征：`AE01`
- 通知特征：`AE02`

## 数据与备份

- 主数据库：`db.sqlite3`
- 设备图片：`media/`
- 删除盒子前的自动备份目录默认是 `D:\backup\boxmanager-auto`
- 如果目标机器没有 D 盘，会自动使用项目下的 `backups/` 目录
- 可用环境变量 `BOX_BACKUP_DIR` 自定义备份目录

仓库里的 `db.sqlite3` 是干净模板：

- 只有 `admin` 管理员账号
- 只有预置单位库（27 个标准单位及其别名）
- 没有库存、盒子、设备、账目或操作记录

## 安全说明

这个项目按局域网内部使用设计：

- 默认管理员密码是 `admin / admin`；
- `ALLOWED_HOSTS` 允许局域网访问；
- 不要把服务直接暴露到公网；
- 如果多人使用，建议先修改管理员密码，再按需创建人员账号并绑定设备。

## 计费与账目

入库操作不再自动生成账目。到“账目”页面手动登记：

- 购买人
- 购买时间
- 名称
- 型号
- 参数
- 数量
- 单价
- 备注

单价支持最多 10 位小数，范围 `0 ～ 99,999,999`。账目支持按购买人、日期范围筛选，并可导出 CSV。

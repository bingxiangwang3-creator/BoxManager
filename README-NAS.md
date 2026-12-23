# 元件盒子 NAS 部署说明（TS-551）

这个版本把“元件盒子”的网页、数据库和 GB20 USB 打印放到 NAS 上，手机和电脑通过 NAS 访问。

## 打印方式

NAS 版不再依赖 Windows 蓝牙：

```text
浏览器/手机 → NAS 上的 Django → /dev/usb/lp0 → GB20
```

`boxui/printer.py` 会自动选择打印传输：

- Windows 本机：继续用 GB20 BLE（原有 Windows 版）；
- Linux/NAS：使用 `boxui/usb_printer.py` 通过内核 `usblp` 打印。

NAS 版连接 GB20 时必须满足：

1. GB20 的 USB 线直接插在 NAS 的 USB 口；
2. QTS 内核识别为 `8888:0026`；
3. NAS 上出现 `/dev/usb/lp0`；
4. `usblp` 模块已加载。

## 重要限制

- 普通 `40×30` 元件盒子标签按 **40×30 原尺寸**发送，不再缩放到 24mm 宽。
- GB20 打印头可用宽度按 **24mm** 处理时用于绳用标签：
  - `25×38+40` 绳用双联标签会把 25mm 纸张左右各 0.5mm 的不可打印边裁掉，标签主体和 40mm 尾巴长度保持不变。
- 当前使用 200dpi 非压缩位图；300dpi 未在本项目中单独验证。
- NAS 版使用 SQLite，适合内部小规模使用。不要让多个应用同时写同一个数据库。
- 容器通过设备 cgroup 权限动态访问 `/dev/usb/lp0`，不再依赖容器启动时打印机必须在位；USB 插拔后会自动重新连接，网页不会因为打印机暂时不在线而启动失败。
- compose 使用 `restart: always`，NAS 重启后 Docker 会尝试自动拉起容器；网页可以先于打印机恢复。
- Web 进程启动时会保持 `/dev/usb/lp0` 打开，并持续被动读取打印机状态；打印前后会等待打印机就绪。这样可以避免 GB20 休眠或回纸定位时把第一次打印任务静默丢掉（表现为需要点两次才出纸）。

## 前置条件

1. NAS 已连接局域网，当前示例地址为 `172.18.16.220`。
2. 在 QTS 的 App Center 安装 **Container Station**。
3. 在 File Station 中创建目录：

```text
/share/Container/boxmanager/BoxManager-NAS
```

4. 将本部署包解压后的全部内容上传到该目录。
5. 默认管理员账号是 `admin`；密码登录时手动输入，正式使用前请修改密码。

## 检查 USB 识别

先用 SSH 登录 NAS：

```sh
ssh admin@172.18.16.220
```

执行：

```sh
lsusb | grep -i 8888:0026
ls -l /dev/usb/lp0
lsmod | grep usblp
dmesg | grep -i -E 'usblp|8888|0026' | tail -20
```

必须能看到：

```text
8888:0026
/dev/usb/lp0
usblp
```

QTS 自带的“控制台 → 外部设备 → USB 打印机”页面不需要启用；NAS 版直接使用 `/dev/usb/lp0`。如果启用 QTS 的 USB 打印共享服务，可能和容器争用该设备。

## 方法 A：Container Station 网页创建

1. 登录 QTS。
2. 打开 **Container Station**。
3. 进入 **应用程序 → 创建**。
4. 选择使用 Docker Compose 创建应用程序。
5. 把 `docker-compose.gui.yml` 的内容粘贴进去，点击验证后创建。

`docker-compose.gui.yml` 已经包含：

```yaml
restart: always
device_cgroup_rules:
  - "c 180:* rwm"
security_opt:
  - seccomp:unconfined
environment:
  BOX_PRINT_TRANSPORT: usb
  BOX_PRINTER_DEVICE: /dev/usb/lp0
  BOX_PRINTER_HEAD_MM: "24"
```

容器入口会创建稳定的 `/dev/usb/lp0` 设备节点，并由 cgroup 规则允许访问 180 号设备；因此打印机未接入时网页仍可启动，接入后自动恢复打印。

部署包内已带中文字体 `fonts/wqy-zenhei.ttc`，容器启动时只需安装 Python 依赖，再启动 Django/Waitress。首次启动可能需要几分钟。

## 方法 B：SSH 构建

```sh
cd /share/Container/boxmanager/BoxManager-NAS
DOCKER_HOST=unix:///var/run/system-docker.sock \
  /share/CACHEDEV1_DATA/.qpkg/container-station/bin/docker-compose up -d --build
```

如果系统使用新版 Docker Compose：

```sh
docker compose up -d --build
```

QTS 的 Container Station 可能没有把 Docker 命令加入 SSH 的 `PATH`；上面的绝对路径是 Container Station 2.3.5 的默认位置。

`Dockerfile` 会复制部署包内的中文字体：

```dockerfile
COPY fonts/wqy-zenhei.ttc /usr/share/fonts/truetype/wqy/wqy-zenhei.ttc
```

图形界面 compose 方式会把这个字体文件挂载到容器中，不需要 apt。

> QTS 4.5.1 自带的 Docker 20.10.3 默认 seccomp 配置会阻止新版 Debian/Python 创建线程，表现为 `can't start new thread`，导致 Waitress 无法启动。因此 compose 中需要 `security_opt: seccomp:unconfined`。这是运行这个容器所必需的，但会降低容器隔离性。

## 访问

```text
http://172.18.16.220:8008/box/
```

## 修改管理员密码

管理员登录后，页面右上角点击“修改密码”，输入当前密码和两次新密码即可；新密码至少 6 位，密码框不会预填。

## 打印测试

以管理员登录后，在设备详情点击 **“发送到打印机”**，选择普通二维码或设备绳用双联标签。

可用环境变量：

| 变量 | 默认 | 说明 |
|---|---|---|
| `BOX_PRINT_TRANSPORT` | Linux 自动 `usb`，Windows 自动 `ble` | `usb` 或 `ble` |
| `BOX_PRINTER_DEVICE` | `/dev/usb/lp0` | 容器内设备节点 |
| `BOX_PRINTER_HEAD_MM` | `24` | 绳用标签适配的打印头可用宽度，按毫米计算；普通 40×30 标签不受影响 |

打印失败时先看页面错误信息；如果提示没有 `/dev/usb/lp0`，用上面的 SSH 命令确认 USB 是否仍在总线中。设备暂时掉线时可以重新插拔；容器会动态重连，通常不需要重启。如果 NAS 重启后被手动停止过，可以在 Container Station 中启动，或执行 `docker start boxmanager`。

## 数据目录

- `data/`：SQLite 数据库，首次启动时会从 `db.seed.sqlite3` 复制一份
- `media/`：设备图片
- `backups/`：删除盒子前的数据库备份

## 文件说明

```text
boxui/printer.py        Windows=BLE，Linux=USB 的传输选择
boxui/usb_printer.py    GB20 Linux USB 协议、标签渲染和 /dev/usb/lp0 写入
boxui/ble_printer.py    原有 Windows BLE 打印
boxui/views.py          打印接口统一调用 printer.print_label
```

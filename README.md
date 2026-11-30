# LinkFlow

Vue 3 + FastAPI + MySQL 8.0 的单管理员活链接与二维码管理系统。电脑和手机均可使用，公开入口无需登录。

## 核心规则

| 类型 | 固定入口 | 可修改内容 | 统计与限制 |
|---|---|---|---|
| 活链接 | `/s/{code}` | 目标网址、备注、启停、302/307、有效期、次数上限 | 支持 |
| 动态二维码 | `/q/{code}` | 绑定的活链接、名称、外观、启停 | 独立统计，继承当前链接的限制 |
| 静态二维码 | 直接编码网址或文本 | 名称和外观；编码内容不可修改 | 无后台跳转、统计或有效期 |

动态二维码换绑后，原图、入口和二维码访问历史保持不变。访问事件保存当时的链接 ID，旧链接统计不会转移到新链接。一次扫码在全站只计一次。同一个链接下的所有二维码与直接访问共用该链接额度。

短码创建后不可修改；删除采用软删除，短码永久保留。删除被动态码绑定的链接前会提示影响，之后可以将这些动态码重新绑定到其他链接。

## NAS 快速部署

部署结构：镜像仓库构建并发布成品镜像 → NAS 拉取 → FRP → 公网 Nginx HTTPS。前端、API、Nginx 在一个应用容器中，连接已有 MySQL。第一版没有 Redis。

1. 在已有 MySQL 8.0 中准备独立的 `linkflow` 数据库和账号，见 [部署说明](docs/部署说明.md)。
2. 在 ACR 设置项目根目录为上下文、`Dockerfile` 为构建文件，构建 `linux/amd64` 成品镜像并发布：

   ```text
   crpi-v2fmzydhnzmlpzjc.cn-shanghai.personal.cr.aliyuncs.com/machenkai/linkflow:latest
   ```

3. 将 `docker-compose.yml` 复制为不纳入 Git 的 `docker-compose.private.yml`，保留已有 ACR 成品镜像地址并填写自己的固定域名、数据库地址、密码、初始管理员密码、随机密钥和可信代理；其他部署使用者可替换为自己的镜像仓库。不需要 `.env`。密码占位值会使应用拒绝启动。Compose 采用简化配置，其余运行参数使用 Docker 默认值。
4. 准备持久化目录：

   ```sh
   mkdir -p /volume1/docker/linkflow/data /volume1/docker/linkflow/logs
   ```

5. 在私有部署文件所在目录运行（NAS 也可将该私有文件独立命名为 docker-compose.yml）：

   ```sh
   docker compose -f docker-compose.private.yml config --quiet
   docker compose -f docker-compose.private.yml pull
   docker compose -f docker-compose.private.yml up -d
   docker compose -f docker-compose.private.yml logs --tail=100 linkflow
   ```

6. 配置已有 FRP，默认 NAS 端口 `12092`，阿里云 FRPS 数据端口示例 `18092`。使用 `deploy/aliyun-nginx-frp.conf.example` 配置域名和证书。
7. 通过正式 HTTPS 域名登录，创建链接，修改目标、换绑二维码，再用微信实机扫码验收。

镜像默认以 root 运行，无需为目录设置 UID 10001，也无需在 Compose 增加 user 配置。容器启动时先执行 Alembic 迁移，再启动服务。初始化密码只创建第一次的管理员；修改环境变量不会覆盖数据库中的密码。公开链接必须使用真实 HTTPS 域名，不能把 localhost 测试二维码直接发给手机。

详细说明：[NAS、FRP 与 ACR 部署](docs/部署说明.md) · [使用与统计口径](docs/使用说明.md) · [备份恢复](docs/备份恢复.md) · [测试报告](docs/测试报告.md) · [项目进度](docs/项目进度.md)

## 备案页脚与健康检查

登录页、管理后台和公开失效提示页显示统一备案信息。公开模板默认关闭备案页脚且文字为空。部署时填入自己域名对应的备案信息并启用；以下仅为显示格式示例：

```yaml
ICP_FOOTER_VISIBLE: "true"
ICP_TEXT: "示例ICP备案号"
ICP_URL: "https://beian.miit.gov.cn/"
PSB_FOOTER_VISIBLE: "true"
PSB_TEXT: "示例公网备案号"
PSB_URL: "https://beian.mps.gov.cn/#/query/webSearch"
```

两项独立开关；关闭或文字留空时隐藏整项，公安备案的警徽与文字共用查询链接。小警徽使用本地资源，来源与权利说明见 `frontend/public/psb-badge.source.md` 和 `NOTICE`，不请求第三方图床。备案链接只接受 HTTPS，文字按普通文本渲染，手机端自动换行。配置通过公开只读的 `/api/v1/site-config` 提供，仅返回这两项，与数据库查询无关。

首次加入页脚和新健康探针需要重新构建镜像。后续只更改备案环境变量时无需重新编译前端，执行 `docker compose up -d --force-recreate linkflow` 应用新值，单纯 restart 不会读取修改后的 Compose。

`ALLOWED_HOSTS` 可以只填正式域名。探针连接容器本机 `127.0.0.1:8080`，携带 `PUBLIC_BASE_URL` 的 Host。Docker 默认通过 `/api/v1/live` 检查 Nginx 和 API。单独执行 `--ready` 则通过 `/api/v1/health` 检查 MySQL。

```sh
docker exec linkflow python /app/deploy/healthcheck.py
docker exec linkflow python /app/deploy/healthcheck.py --ready
docker inspect --format '{{json .State.Health}}' linkflow
```

页面访问、API 请求、登录结果、MySQL 新连接和进程日志同时写入 Docker 输出与独立挂载的 `logs/YYYY/MM/DD/linkflow.log`。通过 `LOG_DIR=/app/logs` 设置容器日志目录，NAS 对应 `/volume1/docker/linkflow/logs`，按北京时间的年月日分目录，跨天自动切换，同一天重启继续追加；历史日志不自动删除。页面服务错误和探针收到的 HTTP 错误都可用请求编号查日志。详见 [部署说明](docs/部署说明.md#容器日志与数据库排查)。

## 本地开发

建议 Python 3.13、Node.js 22.12+；Docker 保留原有 ACR Node 和 Python 3.13 AMD64 基础镜像，ACR 从当前 GitHub 仓库读取根目录 Dockerfile 自动构建，无需新增基础镜像参数。依赖已锁定在 `requirements.txt` 和 `frontend/package-lock.json`。

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
cd frontend
npm ci
```

在项目根目录通过终端环境设置 `DB_HOST`、`DB_PORT`、`DB_NAME`、`DB_USER`、`DB_PASSWORD`、`ADMIN_PASSWORD`（至少 12 字符）和 `APP_SECRET`（至少 32 字符）。必须使用专用开发数据库，不要连接业务库。

```sh
.venv/bin/alembic upgrade head
.venv/bin/python scripts/dev_server.py
```

另一个终端：

```sh
cd frontend
npm run dev
```

打开 `http://127.0.0.1:5173`。开发启动器设置本地公开入口及 `DEVELOPMENT=true`，允许 HTTP Cookie。仅用于本机调试，生产必须关闭 DEVELOPMENT 并使用 HTTPS。开发 API 文档为 `http://127.0.0.1:8000/api/docs`。

## 自行测试

后端测试会清空指定测试库，强制要求 MySQL 库名以 `_test` 结尾。环境变量 `LINKFLOW_TEST_DATABASE_URL` 必须指向可丢弃的独立测试库；未配置时会跳过数据库测试，**跳过不代表通过**。

```sh
.venv/bin/pytest
.venv/bin/ruff check backend scripts deploy main.py
.venv/bin/pip check
docker compose config --quiet
cd frontend
npm run build
npm run test:e2e
```

浏览器测试默认使用本机 Chrome、已启动的开发服务，测试账号为 `admin`，通过 `LINKFLOW_E2E_PASSWORD` 设置对应开发密码。测试会创建链接与二维码；不可针对生产环境运行。可通过 `LINKFLOW_E2E_URL` 指定专用测试地址。

## 源码导航

- `backend/app.py`：认证、管理 API、公开跳转、事务及统计。
- `backend/models.py`、`backend/migrations/`：数据模型和结构迁移。
- `backend/qr.py`：二维码矩阵、PNG/SVG 导出和 Logo 处理。
- `frontend/src/App.vue`、`frontend/src/style.css`：管理界面与响应式布局。
- `deploy/`：容器启动、Nginx、FRP 和阿里云网关配置。

数据库保存长期映射，NAS 数据目录保存 Logo；应一起备份，并保护包含密钥的 Compose。保留域名和映射才能长期延续已发布入口。微信和目标网站自身的拦截策略仍需在正式域名下实测。

## 开源协议与私有配置

本项目原创代码采用 [Apache License 2.0](LICENSE)，版权及第三方标识说明见 [NOTICE](NOTICE)。第三方依赖和外部标识遵循其各自授权。

仓库中的生产站点域名、数据库地址和备案文字均为示例；为兼容现有 ACR 自动打包，必要的基础镜像及成品镜像仓库地址保留。镜像地址不含密码或令牌，认证由构建平台或 Docker 配置提供。正式部署文件、真实密码、密钥、日志及备份应保存在 Git 外，不能用公开模板覆盖已上线配置。现有部署应保留原域名、APP_SECRET、数据库及 data/logs 挂载，才能延续已发布入口和历史数据。详见 [开源与部署配置](docs/开源与部署配置.md)。

重新创建 GitHub 仓库后，即使仓库 URL 没变，也应在 ACR 核对新仓库的代码源授权、main 分支和自动构建触发关联；根目录 Dockerfile 与原 ACR 基础镜像无需因此更改。

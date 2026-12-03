# 飞书机器人私聊通知（本地测试）

这项集成使用 Plane 的后台任务，不需要配置 Webhook 或安装中转服务。默认关闭。启用后只处理指定工作空间：

- 创建工作项时已有负责人（含项目默认负责人），或后来添加、改派负责人：给新负责人发私聊。
- 状态、优先级、截止日期变更：给仍有项目访问权限的当前负责人发私聊，列出新旧值。
- Plane 站内收件箱生成的通知（如评论、提及和其他工作项变更）也会镜像给原收件人。每次事件给同一收件人合为一张飞书卡片，附工作项链接。不会补发历史通知，也不会镜像登录、邀请等邮件。
- 未绑定、已移除或停用的成员不发送，不会改发到群里。分配给自己也会发，方便单人测试。

## 1. 创建飞书应用并查 `open_id`

1. 在[飞书开放平台](https://open.feishu.cn/app)创建**企业自建应用**，添加**机器人**能力。记录应用的 App ID 和 App Secret。
2. 给应用添加[以应用身份发消息](https://open.feishu.cn/document/server-docs/im-v1/message/create)所需权限（例如 `im:message:send_as_bot`）。如果用手机号或邮箱查人，还需要 `contact:user.id:readonly`。在应用的数据权限和可用范围内加入测试成员，然后发布应用版本，按企业设置完成审批。
3. 用[通过手机号或邮箱获取用户 ID](https://open.feishu.cn/document/server-docs/contact-v3/user/batch_get_id)页面的 **API 调试台**，选择**同一个应用**并使用 `tenant_access_token`。查询参数 `user_id_type` 选 `open_id`。请求体填 `{"emails":["person@example.com"]}` 或 `{"mobiles":["实际手机号"]}`，二选一即可。响应中 `code` 为 `0` 时，复制 `data.user_list` 中对应成员的 `user_id`（这个字段此时就是 `ou_` 开头的 `open_id`）。

不用调试台也可以先通过[自建应用获取 tenant_access_token](https://open.feishu.cn/document/server-docs/authentication-management/access-token/tenant_access_token_internal)，再调用 `POST /open-apis/contact/v3/users/batch_get_id?user_id_type=open_id`。不要贴出 App Secret 或 token。查不到时核对应用的数据权限和成员的飞书账号邮箱，或改用绑定手机号。不同飞书应用查到的 `open_id` 不可混用。

## 2. 取得 Plane 用户 ID 并手动绑定

- **测试自己的账号：**在已登录 Plane 的浏览器里打开本机 API 的 `/api/users/me/`（默认本地 API 在 `http://localhost:8000`），抄返回的 `id`。
- **绑定其他成员：**用登录的工作空间管理员账号打开 `/api/workspaces/<工作空间 slug>/members/`，在返回的数据里找到对应成员的 **`member.id`**，不是外层的成员关系 `id`。

在本地未跟踪的 `apps/api/.env` 添加（示例值都要替换）：

```dotenv
FEISHU_APP_ID=cli_your_app_id
FEISHU_APP_SECRET=your_app_secret
FEISHU_WORKSPACE_SLUG=your-workspace
```

`FEISHU_WORKSPACE_SLUG` 是 Plane 地址里工作空间的那段路径，不是显示名称。确认 `APP_BASE_URL` 指向浏览器里实际使用的 Plane 前端地址；本机链接只能从能访问该地址的设备打开。

先应用迁移，然后为每个成员写入一条 PostgreSQL 绑定。以下命令从仓库根目录运行，适用于使用宿主机 `uv` 和 `apps/api/.env` 的开发环境：

```bash
uv --directory apps/api run --env-file .env python manage.py migrate
```

```bash
uv --directory apps/api run --env-file .env python manage.py bind_feishu_user your-workspace 00000000-0000-0000-0000-000000000001 ou_your_open_id
```

也可以用工作空间管理员账号打开工作空间或项目的 **成员** 列表，在姓名右侧的 **Feishu ID** 列点击「编辑」，输入对方的飞书手机号或邮箱，再点「查询并绑定」。查到唯一账号后会保存到同一张表中；再次查询可更换绑定，查询失败会保留原绑定。手机号或邮箱只用于当次查询，不会保存到绑定表。

同一命令可更新该成员的绑定；传 `--remove` 替代最后的 `open_id` 可解除绑定。每个飞书应用在同一工作空间不能将同一个 `open_id` 绑定给多个 Plane 成员。旧版本的 `FEISHU_USER_OPEN_IDS` 不再读取；升级时先把原对应关系用命令写进数据库，再删除 `.env` 中的旧行。用户绑定和 App Secret 都不要提交到代码仓库。

更新代码后重启 API 和 worker。Docker 部署请在使用同样环境变量的 API 容器里执行迁移和绑定命令。宿主机开发的 Celery 可以用 `--pool solo` 启动，避免本机多进程池无法处理任务：

```bash
uv --directory apps/api run --env-file .env celery -A plane worker --loglevel INFO --pool solo
```

查看已绑定成员的工作空间个人主页，可看到飞书 `open_id`，并通过「在 Feishu 中发消息」打开飞书私聊；这个按钮不代替您发送消息。

## 3. 测试通知

1. 在指定工作空间建一条测试任务，负责人选已绑定、且在测试项目里是有效成员的用户。
2. 确认飞书收到机器人私聊后，修改同一任务的状态、优先级或截止日期，核对第二条私聊里的新旧值和任务链接。
3. 若没收到，用下面的命令看本地 Compose worker 日志；重点核对工作空间 slug、Plane 用户 ID、飞书应用可用范围和飞书返回的错误码。发送请求的凭证、收件人 ID 和响应正文不会写进集成日志。

```bash
docker compose -f docker-compose-local.yml logs --tail=100 worker
```

测试完成后，删掉本地的飞书配置（或留空 `FEISHU_APP_ID`），重新加载 worker 即可停用。

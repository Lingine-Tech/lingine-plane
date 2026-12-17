# 飞书补充登录与公司 MCP 签名

默认关闭。保留密码、原 OAuth、API Tokens 和通知。部署前必须应用 db.0130_feishu_login_identity，即使只启用旧员工登录。原先的 `FEISHU_APP_ID`、`FEISHU_APP_SECRET`、`FEISHU_WORKSPACE_SLUG` 仅支持通知及联系映射。工作区管理员可在成员管理中按联系方式查飞书通讯录，服务端通过 batch_get_id 写入 FeishuUserBinding。管理命令 bind_feishu_user 能直接写 open_id。两者都不能独立证明网页登录身份。

## 启用前

1. 核对飞书企业自建应用、租户、通知绑定来源和工作区，确认飞书网页 OAuth 与 Lingine MCP 使用同一应用。不同应用的 open_id 不能直接互用。核验每个已启用员工的 Plane UUID、open_id 和有效成员关系。不要按邮箱合并或自动从通知表生成信任清单。
2. 将经独立核验的 JSON 文件以只读方式挂载给 API，维护权限与工作区管理员分离。将绝对路径写入 FEISHU_LOGIN_MAP。issuer 数组按应用、租户、工作区排列。冲突、未确认的员工继续原登录。

```json
{"issuer":["<app_id>","<tenant_key>","<workspace_slug>"],"users":{"ou_example":"<原用户 UUID>"}}
```

3. 设置上述三个通知变量、FEISHU_TENANT_KEY、固定 HTTPS WEB_URL、FEISHU_LOGIN_ENABLED=1。飞书后台登记 `https://<Plane站点>/auth/feishu/callback/`，确保与 WEB_URL 同源，代理保留尾斜杠，禁记回调查询串、Cookie、认证头和正文。使用安全会话 Cookie，所有实例共享服务端会话与支持原子 add 的 Redis/Valkey。刷新实例配置缓存后检查 /api/instances/ 中的 is_feishu_enabled。先构建 @plane/types，再构建 Web。
4. 在所有 API 副本上配置 LINGINE_PUBLIC_KEY（专用 Ed25519 原始公钥 hex）。私钥只保存在公司 MCP。MCP 的 policy 顶层配置 app、tenant、workspace，与 Plane 的 issuer 一致。

## MCP 代操作权限

升级时先在 MCP 配好全局 workspace，暂停统一入口的 Plane 请求，同步升级两端后再恢复。lm3 拒绝旧 lm1、lm2 请求。移除 LINGINE_ACCESS_MAP 和对应的文件挂载，保留 FEISHU_LOGIN_MAP。旧名单中的只读限制不再生效，上线前核对项目成员及角色。

已通过登录清单核验或通过网页扫码自动开户的在职正式员工均可使用 MCP。Plane 按 open_id 解析本人身份。仅有通知绑定的账号无法通过验证，MCP 请求也不会开户。允许的操作受 API 路由、工作区成员资格和项目权限约束。

lm3 使用 Ed25519 对 URL-safe Base64 编码的 JSON 数组签名，按顺序绑定 Unix 秒、随机数、issuer、open_id、范围、方法、完整路径和查询、正文 SHA-256。GET 只能声明 plane.read，白名单 POST/PATCH 只能声明 plane.write。两端校时，30 秒有效，共享缓存原子占用随机数 60 秒。每次核验有效账号、工作区成员和飞书在职状态，沿用原生项目权限。通讯录权限及可见范围即使关闭 JIT 也必须满足，目录超时或限流会阻止请求。保留原生 API Key 和网页登录。签名不依赖浏览器会话。

## 新员工首次扫码开户（JIT）

先备份数据库，在维护窗口执行 `uv run python manage.py migrate --noinput`，检查 `uv run python manage.py showmigrations db`。0130 新增独立登录身份表，不回填任何通知数据。先按上文完成旧员工核验，保留离职、移除和停用人员的身份占位，防止再次开户。没有老用户时仍需提供同一 issuer 和空的 `"users": {}`。UUID 使用标准小写带连字符格式。清单缺失、重复或格式错误时拒绝。

使用同一企业自建应用。确保已启用飞书邮箱，应用已获获取用户受雇信息（contact:user.employee:readonly）权限，通讯录可见范围覆盖目标员工。先验证 OAuth user_info 的 tenant_key 和 open_id，首次开户再由服务端凭本应用 tenant_access_token 按 open_id 查询 contact/v3/users，严格匹配返回的 open_id。仅接受已激活、未冻结、未离职、未退出的正式员工（employee_type 为整数 1）。查询失败或状态不完整时拒绝。使用通讯录 enterprise_email，不使用个人邮箱或邮箱域名判断身份，旧 FEISHU_JIT_DOMAINS 已移除。

```dotenv
FEISHU_JIT_ENABLED=1
```

普通注册可保持关闭。重启所有 API 副本并刷新实例缓存，核对 is_feishu_jit_enabled。符合条件但缺少企业邮箱时提示“联系管理员创建企业邮箱后重新扫码登录”。邮箱格式无效、邮箱已被占用（含停用账号）、已有未核验通知记录（含软删除）均拒绝开户，不按邮箱合并账号。姓名缺失时使用邮箱前缀，仅保存 HTTPS 头像链接。

首次开户在同一数据库事务中创建不可用密码、已完成引导的资料、默认工作区普通成员（Member 15，员工协作所需，无项目或管理员授权）、独立登录身份及配套通知绑定，写入会话。以应用和 open_id 唯一识别，核对租户和工作区。再次登录不覆盖资料、密码或角色。通知绑定变更可能阻止登录，不能把登录转给另一人。MCP 只核验已有身份和服务名单，不会开户。删除账号或工作区后保留身份占位，不得自动清理。

## 回滚与排障

先设 FEISHU_JIT_ENABLED=0，重启所有 API 并刷新缓存，只停止新开户，已创建账号仍可扫码。域白名单仅在开户时检查，离职须禁用账号、撤销成员及会话和令牌。回退应用版本时保留新表和通知数据，旧版本若需支持已注册员工，先人工核验并补入只读清单。仅在没有真实绑定且已备份、已停止新代码时才可执行 `uv run python manage.py migrate db 0129`，这会删除可信身份和占位，禁止带数据直接降库。

映射、成员或租户不符时拒绝，核实后再改清单。按需调整项目权限、撤销工作区成员资格或禁用账号。删除 MCP 个人配置不会撤销 Plane 权限。撤销只影响后续请求。关闭飞书入口用 FEISHU_LOGIN_ENABLED=0，单独停用 MCP 可移除公钥。重启 API 并更新前端缓存。已建立的普通 Plane 会话仍按原策略有效，如需立即退出按原会话管理流程处理。重新启用前轮换专用签名密钥，旧授权缓存不再读取，自然过期即可。保留通知表和旧令牌。

在隔离的测试栈运行 `pytest plane/tests/contract/app/test_feishu_login.py`。用本地模拟飞书响应，不接触企业通讯录。

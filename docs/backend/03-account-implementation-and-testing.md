# 账号、问卷与基本资料：实现与自测记录

> 路径迁移说明：本文保留原需求／阶段设计的业务含义；当前源码入口、启动命令和运行目录见[迁移索引](migration-guide.md)。实现范围以现行 API 和数据库文档为准。

- 日期：2026-11-22
- 范围：注册、自动登录、登录态恢复、退出、首次问卷、档案查看和编辑。
- 结果：43 项后端用例、12 项真实 HTTP 联调检查、3 条页面流程测试通过；vue-tsc 和 Vite 构建通过。

## 1. 代码落点

| 路径 | 本阶段内容 |
| --- | --- |
| [backend/app/main.py](../../backend/app/main.py) | 独立 FastAPI 入口、账号和档案路由、CSRF/来源校验、错误响应与频率限制 |
| [backend/app/config.py](../../backend/app/config.py) | 数据库路径、Cookie、可信来源和持久化签名密钥配置 |
| [backend/app/database.py](../../backend/app/database.py) | SQLite 初始化、外键、WAL、版本和连接管理 |
| [backend/app/models.py](../../backend/app/models.py) | 四个业务实体 |
| [backend/app/schemas.py](../../backend/app/schemas.py) | 请求/响应类型与字段校验 |
| [backend/app/services.py](../../backend/app/services.py) | 注册事务、会话管理、资料读取、部分更新、删除科目与并发控制 |
| [backend/app/security.py](../../backend/app/security.py) | scrypt 密码哈希、令牌哈希、固定有效期和签名 CSRF |
| [backend/app/errors.py](../../backend/app/errors.py) | 业务错误类型 |
| [backend/app/profile_catalog.json](../../backend/app/profile_catalog.json) | 九科能力代码、年级和偏好选项；联调检查验证与前端一致 |
| [frontend/src/api/client.ts](../../frontend/src/api/client.ts) | Cookie 请求、CSRF 引导及轮换恢复、错误与失效事件 |
| [frontend/src/api/accounts.ts](../../frontend/src/api/accounts.ts) | 真实账号 API 和内存中的当前用户，替换原 Django/Token 预留代码 |
| [frontend/src/api/profiles.ts](../../frontend/src/api/profiles.ts) | 档案读取、保存、清空和删除已取消科目 |
| [frontend/src/data/studentProfile.ts](../../frontend/src/data/studentProfile.ts) | 前端实体类型、空值转换、五档能力与偏好回填 |

AuthView、ProfileOnboardingView、MyProfileView、AppShell 和路由已接入真实服务；原 previewProfile.ts 已移除。frontend/vite.config.ts 将 /api 指向 8001。课程原型仍保留，但本地课程数据按已登录用户 ID 隔离，不自动导入原有公共预览资料。

## 2. 实体与存储

| 实体 | 表 | 职责 |
| --- | --- | --- |
| User | users | 邮箱唯一性、密码哈希与时间信息，首版全部为学生 |
| AuthSession | auth_sessions | 会话归属、哈希令牌、固定 7 天期限、退出撤销 |
| StudentProfile | student_profiles | 学段年级、五组偏好、讲课习惯与 revision |
| StudentSubjectProfile | student_subject_profiles | 分科基础、文字说明和 46 项能力自评映射 |

默认使用 backend/data/mat.sqlite；四张业务表外另有 meta 保存版本。问卷可为空或部分填写，每项自评可以是 1～5、暂不确定、尚未接触或缺失。未学习、学生自评和未来课堂观察不混为一类数据。

密码仅保存独立盐的 scrypt 哈希，登录令牌仅保存哈希。Cookie 为 HttpOnly、SameSite=Lax，支持 HTTPS Secure 配置。浏览器不持久化密码、Token 或正式画像。原 TeachingFlow 数据库和 PPT 模块未迁移。

## 3. 前端流程

1. 通过邮箱、密码、确认密码直接注册，无验证码；成功后自动登录并进入问卷。
2. 问卷按三个步骤填写，题号保持 1～8，跨步骤保留内存中的输入。九科能力表、五组偏好及补充说明全部可选。
3. 保存时提交真实接口；成功后进入工作区，失败保留输入。跳过不发布未提交修改。
4. 我的档案从 SQLite 读取正式资料；编辑回填，保存后返回档案；取消编辑不写库。
5. 普通登录进入工作区，受限链接可先跳转登录再返回；刷新后通过 Cookie 恢复身份。
6. 退出撤销当前会话，重新登录恢复已保存资料。会话到期返回登录。
7. 并发旧版本返回 409，提示重新载入；其他标签页切换账号后，旧表单无法写入新账号。不会静默覆盖。

学习记录保持空状态，PPT、课程生成和课堂功能未接入；此次没有模型或付费 API 调用。

## 4. 自测命令与结果

| 检查 | 命令 | 结果 |
| --- | --- | --- |
| 后端 | python -m pytest backend/tests -q | 43 passed |
| 前端真实 API 联调 | 在 frontend 执行 npm run test:accounts | 12 项通过 |
| 页面表单与路由 | 在 frontend 执行 npm run test:account-pages | 3 passed |
| 类型与构建 | 在 frontend 执行 npm run build | vue-tsc 与 Vite 通过 |
| 依赖审计 | 在 frontend 执行 npm audit | 0 vulnerabilities |

两项前端测试须设置 MAT_TEST_BASE_URL，指向使用临时 SQLite 的 18001 服务，启动方式见 [backend README](../../backend/README.md)。测试不使用日常 8001 的账号库。

后端覆盖邮箱归一化与重复注册、密码边界、确认密码、响应不回显密码、Cookie 和令牌哈希、错误凭据、过期与退出、重启恢复、CSRF 和来源、频率限制、账号隔离、全部科目能力值域、非法输入事务回滚、部分更新、清空、科目删除、年级匹配、并发版本及旧数据库保护。

HTTP 联调运行真实前端 API 模块，覆盖完整保存与恢复、清空与删除、旧版本冲突、CSRF 轮换、网络失败和账号切换保护。

页面测试在 jsdom 中挂载真实 Vue 页面和实际路由，调用临时 HTTP 后端，覆盖注册确认校验、登录拦截与返回目标、问卷填写、编辑回填、取消、保存、退出、错误密码提示、重新登录恢复、内存状态丢失后恢复和跳过问卷。仅将范围外的生成页替换为占位组件。

## 5. 验证边界

原生浏览器自动化连接不可用，因此未完成真实浏览器中的视觉和点击验收；jsdom 页面流程测试与实际浏览器验收分别记录。既有 pytest 插件出现弃用提示，不影响通过结果。

开发测试依赖的 js-beautify 子树通过 overrides 使用 glob 14.0.6 和 minimatch 11.0.9，并在最终依赖状态重新通过页面测试和构建。没有升级或修改旧课堂模块的依赖和代码。

正式部署的反向代理、HTTPS 与多进程频率控制不属于本阶段；本地运行说明及配置项已给出。所有业务归属仍由后端会话验证，不依赖前端路由隐藏。

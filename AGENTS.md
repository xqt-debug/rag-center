# RAG Center 项目指令

## 开发、验证与部署

- 本机工作区用于阅读和修改代码。Steam Deck 是项目的实际运行环境。
- GitHub Actions 在托管 runner 上执行后端测试、前端测试与构建、部署配置检查，并构建和验证容器镜像。默认通过 CI 验证变更。除非用户明确要求，本机不运行测试，也不启动或重启 API、Worker、前端开发服务、Docker Desktop 或项目数据库。
- 部署走 [GitHub Actions 工作流](.github/workflows/ci-cd.yml)。`main` 上的流程通过检查且启用 Steam Deck 部署时，Steam Deck 上的自托管 runner 部署同一次运行验证过的镜像。部署变更通过仓库提交与工作流生效，禁止通过 SSH 直接修改 Steam Deck 上的部署配置或容器。
- 用户要求上线时，以对应提交的 Actions 部署结果为准。需要确认服务运行状态时，使用 Steam Deck 部署流程的健康检查或实际服务地址。部署流程见 [Steam Deck 部署指南](documents/STEAMDECK_DEPLOYMENT.md)。

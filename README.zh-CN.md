# Antigravity Model Prompts

[English](./README.md) | [简体中文](./README.zh-CN.md)

一个用于 Antigravity 的原生插件，在每次模型调用前（`PreInvocation`）根据当前模型名称动态注入对应的 Markdown 系统提示词，同时支持**全局级**与**项目级**配置及文件级增量去重。

## 核心特性

- **双层级自动发现**：同时支持用户全局目录 `~/.gemini/config/model-prompts/` 与工作区项目目录 `.agents/model-prompts/`、`.agent/model-prompts/`。
- **嵌套子目录层级扫描**：当 `cwd` 位于工作区子目录时，自动沿工作区根向下至 `cwd` 逐级加载提示词，保持由外到内的合并顺序。
- **灵活的 JSON 配置**：支持通过 `model-prompts.json` 控制作用域开关、项目级覆盖全局、附加目录与 glob 排除规则。
- **多目录层叠匹配**：不区分大小写并做规范化匹配，先按目录名长度从短到长加载子串匹配目录，最后加载精确匹配目录。
- **作用域隔离的增量去重**：优先在会话 `artifactDirectoryPath/.model_prompt_hook_state.json` 持久化已注入文件哈希，并使用作用域前缀隔离全局与项目同名文件，彻底避免 Orchestrator 双模型交替或会话恢复时重复注入。
- **宿主协议安全兼容**：严格输出 Antigravity `protojson` 与 `hookcaller` 兼容的最小 `injectSteps[].systemMessage` 结构。
- **零第三方依赖**：仅依赖 Python 3 标准库即可运行。

## 仓库结构

```text
antigravity-model-prompts/
├── plugin.json
├── hooks.json
├── assets/
│   └── logo.svg
├── scripts/
│   └── inject_by_model.py
├── skills/
│   └── model-prompts/
│       └── SKILL.md
├── templates/
│   └── _example/
│       ├── 01-role.md
│       └── 02-constraints.md
├── tests/
│   └── test_inject_by_model.py
├── LICENSE
├── README.md
└── README.zh-CN.md
```

## 安装方式

### 通过 Antigravity CLI 在线安装

```bash
agy plugin install https://github.com/abevol/antigravity-model-prompts
```

### 从本地目录安装

```bash
git clone https://github.com/abevol/antigravity-model-prompts.git
agy plugin install ./antigravity-model-prompts
```

可通过以下命令校验本地插件结构是否符合规范：

```bash
agy plugin validate ./antigravity-model-prompts --strict --json
```

### 手动安装

将插件目录复制到全局插件目录 `~/.gemini/config/plugins/model-prompts/`，或工作区目录 `<workspace>/.agents/plugins/model-prompts/`，随后在 Antigravity 的 Customizations 页面中即可看到并管理该插件。

## 全局与项目级配置

### 全局级配置

- 提示词目录：`~/.gemini/config/model-prompts/`
- 可选配置文件：`~/.gemini/config/model-prompts.json`
- 环境变量覆盖：`AGY_MODEL_PROMPTS_GLOBAL_DIR`

### 项目级配置

- 提示词目录：`<workspace>/.agents/model-prompts/` 与 `<workspace>/.agent/model-prompts/`
- 可选配置文件：`<workspace>/.agents/model-prompts.json` 或 `<workspace>/.agent/model-prompts.json`
- 环境变量扩展：`AGY_MODEL_PROMPTS_PROJECT_DIRS`，多个目录以系统路径分隔符分隔

### 配置文件字段说明

全局与项目级均可在 `model-prompts/` 同级目录下放置可选的 `model-prompts.json`：

```json
{
  "enabled": true,
  "inheritGlobal": true,
  "mode": "merge",
  "extraDirs": [
    "shared-prompts"
  ],
  "exclude": [
    "legacy-*",
    "*/draft-*.md"
  ]
}
```

| 字段 | 适用范围 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `enabled` | 全局与项目 | `true` | 设为 `false` 时跳过当前作用域的提示词加载。 |
| `inheritGlobal` | 仅项目 | `true` | 设为 `false` 时，只要当前项目配置生效即屏蔽全局提示词。 |
| `mode` | 仅项目 | `"merge"` | 设为 `"override"` 时等价于 `"inheritGlobal": false`。 |
| `extraDirs` | 全局与项目 | `[]` | 额外提示词根目录列表；相对路径优先基于配置文件所在配置目录解析，不存在时回退至项目根目录。 |
| `exclude` | 全局与项目 | `[]` | glob 排除规则，匹配顶层目录名或相对 POSIX 文件路径。 |

### 合并顺序

当全局与项目级均生效时，系统提示词按以下顺序拼接注入：

1. 全局提示词：`~/.gemini/config/model-prompts/` 及其 `extraDirs`。
2. 项目级提示词：按每个工作区从根目录到 `cwd` 由外到内扫描，同目录内先 `.agents` 后 `.agent`，最后为其 `extraDirs`。

## 模型匹配与文件枚举规则

- 任何以 `.` 或 `_` 开头的目录或文件（如 `_example`、`_disabled`）都会被忽略。
- 模型子目录按 `modelName` 不区分大小写及规范化键进行匹配：先按目录名长度从短到长加载子串匹配目录，再加载精确匹配目录。
- 每个命中目录内递归扫描 `*.md` 文件，按相对 POSIX 路径不区分大小写字典序拼接；空文件会被跳过。

## 增量去重机制

脚本将已注入文件的 SHA-256 哈希保存至会话目录 `artifactDirectoryPath/.model_prompt_hook_state.json`，当其不可用时依次回退至 `transcriptPath` 父目录或系统临时目录。

状态键均带有作用域前缀，防止全局与项目同名文件互相覆盖：

- 主全局目录：`global:<relative_posix_path>`
- 全局附加目录与项目目录：`<scope>:<resolved_root>:<relative_posix_path>`

在同会话后续轮次或 Orchestrator 双模型交替执行期间，已注入且未改动的文件不会重复输出；文件发生修改时仅补注变更部分；无增量时输出 `{}`。

## 命令行诊断与初始化工具

```bash
# 初始化全局或项目级 _example 模板，不会覆盖已有文件
python scripts/inject_by_model.py --init-global
python scripts/inject_by_model.py --init-project /path/to/workspace

# 查看已发现的全局/项目根目录、配置文件与模型子目录
python scripts/inject_by_model.py --list --workspace /path/to/workspace

# 预览指定模型名在当前工作区下实际命中的文件与拼接正文
python scripts/inject_by_model.py --preview "gemini-4-neon-high" --workspace /path/to/workspace

# 临时屏蔽全局提示词，仅预览项目级提示词
python scripts/inject_by_model.py --preview "gemini-4-neon-high" --workspace /path/to/workspace --no-global
```

## 开发与测试

使用 Python 标准库 `unittest` 运行完整离线测试套件：

```bash
python -m unittest discover -s tests -v
```

## 常见问题排查

- **Hook 输出被宿主拒绝或无注入效果**：请确保 `build_hook_response` 仅返回 `{"injectSteps": [{"systemMessage": {"systemMessage": "..."}}]}`，不要附加 `metadata` 字段。Antigravity 的 `protojson` 会拒绝非字符串值，`hookcaller` 在处理字符串型 `metadata` 时也会触发类型转换 panic。
- **旧会话在升级前写入过失败状态**：删除对应会话产物目录中的 `.model_prompt_hook_state.json`，或开启新会话即可恢复注入。

## 开源协议

[MIT](./LICENSE)

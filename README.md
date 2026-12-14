# Caidao8 Tax Practice Automation (`caidao8-tax-auto`)

面向财刀网（`tax.caidao8.com` / `practise.caidao8.com`，衡信智慧税务实训平台）的命令行工具（CLI）与零依赖 Web 控制台，用于普通实训任务的接口自动化测试、数据核验与流程演示。

> **安全与使用边界**：本工具仅读取并执行平台中的「普通实训任务」（支持清除重做），**不涉及且不触碰**任何竞赛或限次考试模块；仅供个人学习、接口协议研究与教学辅助使用。

---

## 功能支持矩阵

| 子系统模块 | CLI 命令 | 支持情况 | 实现方式 |
| --- | --- | --- | --- |
| **电子税务局网厅申报平台**（企税汇缴、增值税及附加税费等） | `run-sheet` / `run-cit` | 已支持 | 读取 `logjson` 中 `pcodeReportMap` 表项批量保存、勾选、上报与评估 |
| **全面数字化的电子发票开具 4.0**（`practise.caidao8.com`） | `run-inv` | 已支持 | 客户/商品增改、自动调额、折扣行、差额开票、特定业务（建筑/货运/不动产销售/不动产租赁）、全额与部分红冲 |
| **税务数字账户（发票认证 4.0）** | `run-auth` | 已支持 | 读取抵扣/不抵扣候选清单并提交勾选、统计确认与评估 |
| **多模块综合实训** | `run-all` / `run-account` | 已支持 | 按网厅申报 -> 数电开票 -> 发票认证顺序串联执行 |
| 旧版防伪税控 / 旧版综合服务平台 / 个税扣缴与汇算 | - | 暂未适配 | 暂无对应接口适配 |

---

## 快速上手

### 1. 环境要求
- Python 3.10+（纯标准库实现，无第三方 Python 依赖）
- `poppler-utils`（提供 `pdftotext`，仅在需要 AI 解析新案例 PDF 时使用）

### 2. 配置环境变量
```bash
cp .env.example .env
# 按需填写 AI_URL / AI_KEY（用于新案例 PDF 解析）及 Web 端口
```

### 3. 启动 Web 控制台
```bash
python3 caidao_web.py
# 默认监听 http://0.0.0.0:8098
```
打开浏览器访问控制台，输入学校代码、学号与密码即可查询任务列表、查看实时成绩与得分明细、单模块或整账号执行实训任务。

### 4. CLI 常用命令
```bash
# 查询任务列表
python3 caidao_cli.py --school <学校代码> --user <学号> --pwd <密码> list

# 查询当前成绩单与得分明细
python3 caidao_cli.py --school <学校代码> --user <学号> --pwd <密码> scores
python3 caidao_cli.py --school <学校代码> --user <学号> --pwd <密码> scorelog --logid <logid>

# 执行单个综合案例（自动匹配内置方案或下载 PDF + AI 解析）
python3 caidao_cli.py --school <学校代码> --user <学号> --pwd <密码> run-all --activity <activityId>

# 仅执行网厅申报 / 数电开票 / 发票认证
python3 caidao_cli.py --school <学校代码> --user <学号> --pwd <密码> run-sheet --activity <activityId> --industry auto
python3 caidao_cli.py --school <学校代码> --user <学号> --pwd <密码> run-inv --activity <activityId> --plan-in plans/plan_case00.json --no-clear
python3 caidao_cli.py --school <学校代码> --user <学号> --pwd <密码> run-auth --activity <activityId>
```

### 5. Docker 部署
```bash
cp .env.example .env
docker compose up -d --build
```

---

## 目录结构
```text
.
├── caidao_cli.py       # 核心客户端与 CLI 入口
├── caidao_web.py       # 零依赖 Web 控制台（HTTP + SSE/轮询日志）
├── tax_codes.json      # 税收分类编码库（4,258 条）
├── plans/              # 示例案例结构化开票计划
├── Dockerfile
├── docker-compose.yml
├── .env.example
└── LICENSE             # MIT
```

## License
MIT License


## 新增支持（2026-12-14 v5）
- **自然人税收管理实训系统 4.0（`run-zrr`）**：自动导入人员模板、报送反馈、专项附加扣除（子女教育/赡养老人）、工资薪金、预填、综合所得申报、三方协议缴款与评分。
- **多税种综合网厅申报**：支持小规模增值税、企税季报、印花税、小企业财报、社保 5 税种联合申报及增值税新试点报表。
- **税务数字账户不抵扣原因识别**与 **`/student/scores` 全量分页读取**。

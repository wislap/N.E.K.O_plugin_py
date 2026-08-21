# PR #1: 数据采集基础 + 概览页增强

## ✅ 完成状态

所有计划任务已完成：
- [x] 创建数据库 migration
- [x] 创建 PluginViewLog 数据模型
- [x] 实现 AnalyticsService 核心服务
- [x] 在插件详情接口添加浏览量埋点
- [x] 增强开发者概览 API 和 Schema
- [x] 前端更新概览页展示
- [x] 编写后端测试
- [x] 回填历史数据

## 📝 变更摘要

### 后端变更

#### 1. 新增数据表
- **plugin_view_logs**: 浏览日志表（BigInteger ID，支持亿级记录）
- **plugins 表新增字段**:
  - `view_count`: 累计浏览量
  - `comment_count`: 评论数（回填历史数据）
  - `issue_count`: Issues 数（回填历史数据）
- **新增索引**:
  - `ix_plugin_view_logs_plugin_viewed` (plugin_id, viewed_at)
  - `idx_plugins_author_status` (author_id, status)

#### 2. 新增服务层
**`app/services/analytics_service.py`**:
- `record_view()`: 记录浏览事件，O(log N) 复杂度
- `get_week_stats()`: 获取本周统计，3个独立查询无N+1问题
- `get_plugin_notifications()`: 按插件分组的新评论/Issues，单次查询O(M + N log N)

#### 3. API 增强
**`app/schemas/developer_dashboard.py`**:
```python
DeveloperDashboardMetrics 新增字段:
- total_views: 累计浏览量
- week_views: 本周浏览
- week_comments: 本周评论
- week_issues: 本周Issues

新增 PluginNotificationItem:
- plugin_id, plugin_name, plugin_slug
- new_comments, new_issues
```

**`GET /me/developer-dashboard` 响应增强**:
```json
{
  "metrics": {
    "total_views": 12345,
    "week_views": 156,
    "week_comments": 12,
    "week_issues": 3
  },
  "plugin_notifications": [
    {
      "plugin_id": 1,
      "plugin_name": "插件A",
      "plugin_slug": "plugin-a",
      "new_comments": 3,
      "new_issues": 2
    }
  ]
}
```

#### 4. 浏览量埋点
**`app/routers/plugins.py`**:
- `GET /plugins/slug/{slug}`: 添加 BackgroundTasks 异步记录浏览
- `GET /plugins/{plugin_id}`: 同上
- 使用 FastAPI BackgroundTasks，不阻塞响应

### 前端变更

#### 1. 类型定义更新
**`NEKO_Plugins_Market/src/services/developerDashboard.ts`**:
- 扩展 `DeveloperDashboardMetrics` 接口
- 新增 `PluginNotificationItem` 接口
- 更新 `DeveloperDashboardData` 接口

#### 2. 概览页面增强
**`NEKO_Plugins_Market/src/pages/DeveloperDashboard.tsx`**:

新增两个区域：

**本周统计卡片**:
```tsx
<section>
  <h2>本周动态</h2>
  - 本周浏览: +156 (Eye icon)
  - 本周下载: +89 (Download icon)
  - 本周评论: +12 (MessageSquare icon)
</section>
```

**插件通知列表**:
```tsx
<section>
  <h2>需要关注</h2>
  {plugin_notifications.map(item => (
    <Link to={`/plugins/${item.plugin_slug}`}>
      {item.plugin_name}
      {item.new_comments}条新评论
      {item.new_issues}个新Issue
    </Link>
  ))}
</section>
```

#### 3. i18n 翻译
**中文** (`zh-CN/common.json`):
- weekStats: "本周动态"
- weekViews: "本周浏览"
- pluginNotifications: "需要关注"
- newCommentsCount: "{{count}}条新评论"
- newIssuesCount: "{{count}}个新Issue"

**英文** (`en-US/common.json`):
- weekStats: "Weekly Activity"
- weekViews: "Views This Week"
- pluginNotifications: "Needs Attention"
- 等等

### 测试

**`tests/test_analytics_service.py`**:
- `test_record_view()`: 验证浏览记录
- `test_get_week_stats()`: 验证本周统计逻辑
- `test_get_plugin_notifications()`: 验证通知查询

## 🎯 性能保证

### 查询复杂度分析

| 功能 | 复杂度 | 说明 |
|------|--------|------|
| 记录浏览 | O(log N) | 单条 INSERT + 单行 UPDATE |
| 本周统计 | O(M log N) | M=插件数，N=记录数，使用索引 |
| 插件通知 | O(M + N log N) | 单次查询，相关子查询 |

### 索引使用

所有查询都使用索引：
- `ix_plugin_view_logs_plugin_viewed` 支持按插件+时间范围查询
- `idx_plugins_author_status` 支持按作者查询插件
- 现有的 conversation 和 issues 索引支持评论/Issues 统计

### 无 N+1 问题

- **本周统计**: 3个独立的聚合查询，不是 N 个插件 × 3个查询
- **插件通知**: 单次查询 + 相关子查询，不是逐个插件查询

## 📊 数据库影响

### 新增存储

- **plugin_view_logs**: 假设每天10万条 × 90天 = 900万条
  - 每条约50字节 = 450MB（可接受）
- **plugins 表**: 3个 INTEGER 字段 × 插件数，可忽略不计

### Migration 安全性

- 使用 `server_default="0"` 避免表锁
- 回填操作在 migration 中执行，一次性完成
- Downgrade 路径完整

## 🚀 部署说明

### 1. 运行 Migration

```bash
# 需要设置环境变量（生产环境）
export ENVIRONMENT=development  # 或配置 .env 文件

# 升级数据库
alembic upgrade head
```

### 2. 回填数据

Migration 会自动回填：
- comment_count: 从 conversation_messages 统计
- issue_count: 从 plugin_issues 统计
- view_count: 从 0 开始（无历史数据）

### 3. 前端构建

```bash
cd NEKO_Plugins_Market
npm run build
```

### 4. 验证

- 访问插件详情页，检查浏览日志是否记录
- 访问 `/developer` 概览页，检查本周数据和插件通知

## ⚠️ 注意事项

### 历史数据缺失

- **浏览量**: 从部署时刻开始记录，无历史数据
- **建议**: 前端显示"数据采集中"提示

### 性能监控

- 监控 `plugin_view_logs` 表增长速度
- 如果写入QPS过高，可以加 Redis 缓冲批量写入

### 数据清理

- 当前无自动清理机制
- PR#3 会添加定期清理90天前的旧日志

## 📂 变更文件清单

### 新增文件
- `alembic/versions/20260822_0001_plugin_analytics.py` (Migration)
- `app/models/analytics.py` (数据模型)
- `app/services/analytics_service.py` (核心服务)
- `tests/test_analytics_service.py` (测试)
- `design_doc_analytics.md` (设计文档)

### 修改文件
- `app/models/__init__.py` (导入新模型)
- `app/models/plugin.py` (添加 view_logs 关系)
- `app/routers/plugins.py` (浏览量埋点)
- `app/schemas/developer_dashboard.py` (Schema 扩展)
- `app/services/developer_dashboard_service.py` (集成 analytics_service)
- `NEKO_Plugins_Market/src/services/developerDashboard.ts` (类型定义)
- `NEKO_Plugins_Market/src/pages/DeveloperDashboard.tsx` (UI 更新)
- `NEKO_Plugins_Market/src/i18n/locales/zh-CN/common.json` (中文翻译)
- `NEKO_Plugins_Market/src/i18n/locales/en-US/common.json` (英文翻译)

## ✨ 用户价值

### 开发者可以：
1. **看到浏览量**: 了解插件的曝光度
2. **追踪本周动态**: 快速了解最近7天的表现
3. **收到及时通知**: 最近3天的新评论和Issues，按插件分组展示
4. **一目了然**: 所有数据在概览页集中展示

### 与交接文档对比

交接文档要求的5项中，PR#1 完成了数据基础：
- ✅ 数据采集和展示功能
- ⏳ 导航整合（PR#3）
- ⏳ 命名统一（PR#3）
- ⏳ 侧边栏简化（PR#3）

## 🔜 后续工作

**PR#2**: 趋势图 + 定时聚合
- 等待至少7天数据积累
- 实现 `plugin_daily_stats` 聚合表
- 提供趋势图 API 和前端页面

**PR#3**: 导航整合 + 优化清理
- 完成交接文档的5项要求
- 性能优化和慢查询监控
- 旧日志清理任务

## 🎉 PR #1 已就绪

代码已完成，可以提交 PR 进行 Code Review。

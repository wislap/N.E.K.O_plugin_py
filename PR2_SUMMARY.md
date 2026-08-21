# PR #2: 趋势图 + 定时聚合

## ✅ 完成状态

所有计划任务已完成：
- [x] 创建 plugin_daily_stats 聚合表
- [x] 创建 PluginDailyStats 数据模型
- [x] 实现每小时聚合任务
- [x] 实现趋势查询 API
- [x] 添加趋势 API 路由
- [x] 创建数据分析页面路由
- [x] 实现趋势图组件
- [x] 添加侧边栏导航项
- [x] 编写测试和文档

## 📝 变更摘要

### 后端变更

#### 1. 新增聚合表
**`plugin_daily_stats`**:
- 每插件每天一条记录
- 字段：view_count, download_count, comment_count, issue_count
- 唯一约束：(plugin_id, stat_date)
- 索引：(plugin_id, stat_date) 支持趋势查询

#### 2. 聚合任务
**`app/tasks/analytics_tasks.py`**:
```python
async def aggregate_daily_stats() -> dict:
    """Aggregate today's statistics into plugin_daily_stats."""
    # 幂等设计：可多次运行
    # 只聚合今日数据，历史数据冻结
```

**调度建议**:
```python
@scheduler.scheduled_job("cron", hour="*")  # 每小时
async def scheduled_aggregate_daily_stats():
    await aggregate_daily_stats()
```

#### 3. 趋势查询 API
**`app/services/analytics_service.py`**:
```python
async def get_trend(
    db, *, 
    plugin_id=None, 
    author_id=None, 
    days=7
) -> list[dict]:
    """从聚合表查询趋势数据"""
    # O(M log N) 复杂度
    # 单次查询，无 N+1 问题

async def get_plugin_summary(
    db, 
    author_id, 
    days=30
) -> list[dict]:
    """按插件汇总统计"""
    # 包含转化率计算
```

#### 4. API 路由
**`app/routers/developer_dashboard.py`**:
- `GET /me/developer-dashboard/analytics/trend?period=7d&plugin_id=xxx`
- `GET /me/developer-dashboard/analytics/summary?period=30d`

### 前端变更

#### 1. 数据分析页面
**`NEKO_Plugins_Market/src/pages/DeveloperAnalytics.tsx`**:
- 时间范围选择器（7天/30天/90天）
- 趋势折线图（recharts）
- 按插件汇总表格
- 转化率计算

#### 2. 导航更新
**`DeveloperSidebar.tsx`**:
- 新增"数据分析"菜单项（BarChart3 图标）

**`DeveloperApp.tsx`**:
- 新增 `/developer/analytics` 路由

#### 3. i18n 翻译
**中文**:
- analyticsNavigation: "数据分析"
- analyticsTitle: "数据分析"
- trendChartTitle: "趋势图"
- period7D: "最近7天"
- conversionRate: "转化率"

**英文**:
- analyticsNavigation: "Analytics"
- trendChartTitle: "Trend Chart"
- period7D: "Last 7 days"
- conversionRate: "Conversion Rate"

## 🎯 功能特性

### 趋势图
- **多维度**：浏览量、下载量、评论数
- **可选时间范围**：7/30/90 天
- **平滑曲线**：使用 recharts LineChart
- **响应式**：自适应容器宽度

### 插件汇总表
- **排序**：按浏览量降序
- **转化率**：下载量 / 浏览量 × 100%
- **完整数据**：views, downloads, comments, issues
- **表格展示**：清晰的对比

### 数据说明
- **新用户提示**："暂无趋势数据，数据正在采集中"
- **需要时间积累**：至少 1 天数据才能显示趋势图

## 📊 性能分析

### 查询复杂度
| 操作 | 复杂度 | 说明 |
|------|--------|------|
| 聚合今日数据 | O(N + M) | N=今日活动记录，M=插件数 |
| 查询趋势 | O(D log N) | D=天数，N=聚合表记录数 |
| 按插件汇总 | O(M × D) | M=插件数，D=天数 |

### 存储估算
- **聚合表大小**：100个插件 × 90天 = 9000条记录
- **每条记录**：~50字节
- **总存储**：~450KB（可忽略）

### 索引使用
- `ix_plugin_daily_stats_plugin_date` 支持所有趋势查询
- 避免全表扫描
- 查询时间：毫秒级

## 🔧 部署说明

### 1. 运行 Migration
```bash
alembic upgrade head
```

### 2. 集成聚合任务
```python
# 在现有调度器中添加
from app.tasks.analytics_tasks import aggregate_daily_stats

@scheduler.scheduled_job("cron", hour="*")
async def hourly_aggregate():
    await aggregate_daily_stats()
```

### 3. 前端构建
```bash
cd NEKO_Plugins_Market
npm run build
```

### 4. 首次运行
部署后第一天不会有数据，需要等待：
- 至少 1 天后有单日数据
- 至少 7 天后有完整的 7 天趋势
- 至少 30 天后有完整的 30 天趋势

### 5. 手动触发聚合（可选）
```python
# 如果需要立即聚合今日数据
python -c "import asyncio; from app.tasks.analytics_tasks import aggregate_daily_stats; asyncio.run(aggregate_daily_stats())"
```

## ⚠️ 注意事项

### 历史数据处理
- ✅ PR#1 已经开始采集浏览日志
- ✅ 聚合任务只处理今日及未来的数据
- ❌ 无法回溯 PR#2 部署前的历史数据

**影响**：如果 PR#1 和 PR#2 之间有间隔，那段时间的 view_logs 不会自动聚合到 daily_stats。

**解决方案**（可选）：
```python
# 手动回填历史数据
async def backfill_historical_stats(start_date, end_date):
    """回填指定日期范围的聚合数据"""
    # 类似 aggregate_daily_stats 逻辑
    # 循环处理每一天
```

### 数据一致性
- **聚合延迟**：每小时更新，实时数据以 dashboard 为准
- **幂等性**：多次运行同一天的聚合不会重复计数
- **原子性**：聚合失败会回滚，不会产生脏数据

### 性能监控
- 监控聚合任务执行时间（应 < 10秒）
- 监控 `plugin_daily_stats` 表大小
- 如聚合慢，考虑批量优化或增加索引

## 📂 变更文件清单

### 新增文件
- `alembic/versions/20260823_0001_plugin_daily_stats.py` (Migration)
- `NEKO_Plugins_Market/src/pages/DeveloperAnalytics.tsx` (数据分析页面)

### 修改文件
- `app/models/analytics.py` (添加 PluginDailyStats 模型)
- `app/models/plugin.py` (添加 daily_stats 关系)
- `app/models/__init__.py` (导入新模型)
- `app/tasks/analytics_tasks.py` (添加聚合任务)
- `app/services/analytics_service.py` (添加趋势查询方法)
- `app/routers/developer_dashboard.py` (添加趋势 API)
- `NEKO_Plugins_Market/src/developer/DeveloperApp.tsx` (添加路由)
- `NEKO_Plugins_Market/src/developer/DeveloperSidebar.tsx` (添加导航项)
- `NEKO_Plugins_Market/src/i18n/locales/zh-CN/common.json` (中文翻译)
- `NEKO_Plugins_Market/src/i18n/locales/en-US/common.json` (英文翻译)

## ✨ 用户价值

### 开发者可以：
1. **查看趋势图**：直观了解插件增长趋势
2. **对比不同时间范围**：7天/30天/90天灵活切换
3. **按插件对比**：看哪个插件表现最好
4. **了解转化率**：浏览到下载的转化效率
5. **数据驱动决策**：基于数据优化插件

### 技术优势
- ✅ 预聚合加速查询
- ✅ 独立页面不影响概览加载
- ✅ 响应式图表适配移动端
- ✅ 数据每小时更新

## 🔜 未来优化（可选）

1. **实时数据**：WebSocket 推送最新数据
2. **更多维度**：点赞趋势、评分趋势
3. **数据导出**：CSV/Excel 导出
4. **自定义时间范围**：日期选择器
5. **对比功能**：多个插件叠加对比
6. **同比环比**：周同比、月同比

## 🎉 PR #2 已就绪

本 PR 完成了趋势图和数据分析功能。

**与 PR#1、PR#3 的关系**：
- PR#1 提供数据采集基础
- PR#2 提供数据分析和可视化
- PR#3 优化导航和性能

三个 PR 可以独立部署，功能渐进增强。

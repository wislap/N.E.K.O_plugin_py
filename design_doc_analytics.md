# 开发者中心数据架构设计

## 1. 新增数据表

### 1.1 插件浏览记录表 `plugin_view_logs`

**用途**：记录每次插件详情页浏览，支持浏览量统计和趋势分析

```sql
CREATE TABLE plugin_view_logs (
    id BIGSERIAL PRIMARY KEY,
    plugin_id INTEGER NOT NULL REFERENCES plugins(id) ON DELETE CASCADE,
    user_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL,  -- 可选，未登录为NULL
    session_id VARCHAR(64) NULL,  -- 用于去重同一会话的重复浏览
    ip_hash VARCHAR(64) NULL,     -- IP哈希，用于匿名用户去重
    viewed_at TIMESTAMP NOT NULL DEFAULT NOW(),
    
    INDEX idx_plugin_view_logs_plugin_viewed (plugin_id, viewed_at),
    INDEX idx_plugin_view_logs_viewed (viewed_at)
);
```

**设计考虑**：
- 每次访问插件详情页记录一条
- 同一 session 5分钟内重复访问不计数（应用层去重）
- 支持按日期范围聚合查询
- 定期归档旧数据（如保留90天明细）

---

### 1.2 插件每日统计表 `plugin_daily_stats`

**用途**：每日聚合数据，加速趋势图查询

```sql
CREATE TABLE plugin_daily_stats (
    id SERIAL PRIMARY KEY,
    plugin_id INTEGER NOT NULL REFERENCES plugins(id) ON DELETE CASCADE,
    stat_date DATE NOT NULL,
    
    -- 浏览和下载
    view_count INTEGER NOT NULL DEFAULT 0,
    download_count INTEGER NOT NULL DEFAULT 0,
    
    -- 用户互动
    new_comments INTEGER NOT NULL DEFAULT 0,
    new_issues INTEGER NOT NULL DEFAULT 0,
    new_likes INTEGER NOT NULL DEFAULT 0,
    
    -- 累计值快照（用于计算增量）
    total_views INTEGER NOT NULL DEFAULT 0,
    total_downloads INTEGER NOT NULL DEFAULT 0,
    total_comments INTEGER NOT NULL DEFAULT 0,
    total_issues INTEGER NOT NULL DEFAULT 0,
    total_likes INTEGER NOT NULL DEFAULT 0,
    
    created_at TIMESTAMP NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP NOT NULL DEFAULT NOW(),
    
    UNIQUE (plugin_id, stat_date),
    INDEX idx_plugin_daily_stats_plugin_date (plugin_id, stat_date)
);
```

**更新策略**：
- 定时任务每小时更新今天的数据
- 昨天及以前的数据不再修改（历史冻结）
- 支持补偿性回填

---

### 1.3 开发者通知已读状态表 `developer_notification_read_status`

**用途**：追踪开发者对每个插件的评论/Issues 的已读状态

```sql
CREATE TABLE developer_notification_read_status (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    plugin_id INTEGER NOT NULL REFERENCES plugins(id) ON DELETE CASCADE,
    
    -- 已读到的最新位置
    last_comment_read_at TIMESTAMP NULL,
    last_issue_read_at TIMESTAMP NULL,
    
    -- 冗余计数（可选，用于快速显示）
    unread_comments INTEGER NOT NULL DEFAULT 0,
    unread_issues INTEGER NOT NULL DEFAULT 0,
    
    updated_at TIMESTAMP NOT NULL DEFAULT NOW(),
    
    UNIQUE (user_id, plugin_id),
    INDEX idx_developer_notification_read_status_user (user_id)
);
```

**更新逻辑**：
- 开发者访问插件的评论/Issues 页面时更新
- 新评论/Issues 创建时，触发计数器更新

---

### 1.4 插件作者全局统计表 `author_global_stats`

**用途**：作者级别的聚合统计，避免每次查询所有插件

```sql
CREATE TABLE author_global_stats (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    
    published_plugins INTEGER NOT NULL DEFAULT 0,
    total_views INTEGER NOT NULL DEFAULT 0,
    total_downloads INTEGER NOT NULL DEFAULT 0,
    total_likes INTEGER NOT NULL DEFAULT 0,
    total_comments INTEGER NOT NULL DEFAULT 0,
    total_issues INTEGER NOT NULL DEFAULT 0,
    
    -- 本周数据（每周一重置）
    week_start_date DATE NOT NULL,
    week_views INTEGER NOT NULL DEFAULT 0,
    week_downloads INTEGER NOT NULL DEFAULT 0,
    week_comments INTEGER NOT NULL DEFAULT 0,
    week_issues INTEGER NOT NULL DEFAULT 0,
    
    updated_at TIMESTAMP NOT NULL DEFAULT NOW()
);
```

**更新策略**：
- 插件数据变化时异步更新
- 每周一定时任务重置本周计数

---

## 2. 修改现有表

### 2.1 在 `plugins` 表添加字段

```sql
ALTER TABLE plugins 
ADD COLUMN view_count INTEGER NOT NULL DEFAULT 0,
ADD COLUMN comment_count INTEGER NOT NULL DEFAULT 0,
ADD COLUMN issue_count INTEGER NOT NULL DEFAULT 0;

CREATE INDEX idx_plugins_author_status ON plugins(author_id, status);
```

---

## 3. API 设计

### 3.1 开发者概览 API（增强）

```
GET /api/me/developer-dashboard
```

**Response:**
```json
{
  "metrics": {
    "published_plugins": 5,
    "total_views": 12345,
    "total_downloads": 1234,
    "total_likes": 89,
    "week_views": 156,
    "week_downloads": 89,
    "week_comments": 12,
    "week_issues": 3
  },
  "trend_preview": {
    "last_7_days": [
      {"date": "2024-01-15", "views": 20, "downloads": 5},
      {"date": "2024-01-16", "views": 25, "downloads": 8},
      ...
    ]
  },
  "action_total": 5,
  "action_total_capped": false,
  "actions": [...],
  "plugin_notifications": [
    {
      "plugin_id": 1,
      "plugin_name": "插件A",
      "plugin_slug": "plugin-a",
      "unread_comments": 3,
      "unread_issues": 2,
      "latest_comment_at": "2024-01-16T10:00:00Z",
      "latest_issue_at": "2024-01-16T12:00:00Z"
    }
  ]
}
```

---

### 3.2 数据分析 API（新增）

```
GET /api/me/developer-dashboard/analytics?period=7d&plugin_id=xxx
```

**Parameters:**
- `period`: `7d` | `30d` | `90d`
- `plugin_id`: 可选，筛选单个插件

**Response:**
```json
{
  "period": "7d",
  "plugin_id": null,  // null表示全部插件
  "trends": {
    "views": [
      {"date": "2024-01-10", "value": 100},
      {"date": "2024-01-11", "value": 120},
      ...
    ],
    "downloads": [...],
    "comments": [...],
    "issues": [...]
  },
  "by_plugin": [
    {
      "plugin_id": 1,
      "plugin_name": "插件A",
      "views": 1000,
      "downloads": 200,
      "conversion_rate": 0.20,
      "comments": 12,
      "issues": 3
    }
  ],
  "summary": {
    "total_views": 5000,
    "total_downloads": 800,
    "avg_conversion_rate": 0.16
  }
}
```

---

### 3.3 标记已读 API（新增）

```
POST /api/me/developer-dashboard/mark-read
```

**Body:**
```json
{
  "plugin_id": 123,
  "type": "comments" | "issues"
}
```

**Response:**
```json
{
  "success": true,
  "unread_count": 0
}
```

---

## 4. 数据采集实现

### 4.1 浏览量埋点

在 `app/routers/plugins.py` 的插件详情接口中：

```python
@router.get("/{slug}", response_model=PluginDetail)
async def get_plugin_detail(
    slug: str,
    current_user: User | None = Depends(get_current_user_optional),
    db: AsyncSession = Depends(get_db),
):
    plugin = await PluginService.get_plugin_by_slug(db, slug)
    if not plugin or plugin.status != PluginStatus.APPROVED:
        raise HTTPException(404)
    
    # 记录浏览事件（异步，不阻塞响应）
    await analytics_service.record_view(
        db, 
        plugin_id=plugin.id,
        user_id=current_user.id if current_user else None,
        session_id=request.cookies.get("session_id"),
        ip_address=request.client.host
    )
    
    return await build_plugin_detail(db, plugin, current_user)
```

---

### 4.2 评论/Issues 通知逻辑

当新评论/Issue 创建时：

```python
# 在 conversation_surface_service.py 或 plugin_issue_service.py

async def add_plugin_comment(...):
    # 创建评论
    message = await conversation_service.create_message(...)
    
    # 通知插件作者
    plugin = await get_plugin(db, plugin_id)
    if plugin.author_id != actor.id:
        await notification_service.add(
            db,
            user_id=plugin.author_id,
            type="plugin.new_comment",
            title_key="notifications.plugin_comment.title",
            title_params={"plugin_name": plugin.name},
            target_url=f"/plugins/{plugin.slug}#comments"
        )
        
        # 更新未读计数
        await analytics_service.increment_unread_comments(
            db,
            plugin_id=plugin.id,
            author_id=plugin.author_id
        )
```

---

## 5. 定时任务

### 5.1 每小时聚合任务

```python
# app/tasks/analytics_aggregation.py

@scheduler.task(cron="0 * * * *")  # 每小时执行
async def aggregate_daily_stats():
    """聚合今日的统计数据"""
    today = date.today()
    
    # 聚合浏览量
    await db.execute("""
        INSERT INTO plugin_daily_stats (plugin_id, stat_date, view_count, total_views)
        SELECT 
            plugin_id, 
            DATE(viewed_at),
            COUNT(*),
            (SELECT view_count FROM plugins WHERE id = plugin_id)
        FROM plugin_view_logs
        WHERE DATE(viewed_at) = :today
        GROUP BY plugin_id, DATE(viewed_at)
        ON CONFLICT (plugin_id, stat_date) 
        DO UPDATE SET 
            view_count = EXCLUDED.view_count,
            total_views = EXCLUDED.total_views,
            updated_at = NOW()
    """, {"today": today})
    
    # 类似地聚合其他指标...
```

### 5.2 每周一重置本周计数

```python
@scheduler.task(cron="0 0 * * 1")  # 每周一00:00
async def reset_weekly_stats():
    """重置本周统计"""
    week_start = date.today()
    await db.execute("""
        UPDATE author_global_stats
        SET week_start_date = :week_start,
            week_views = 0,
            week_downloads = 0,
            week_comments = 0,
            week_issues = 0
    """, {"week_start": week_start})
```

---

## 6. 数据迁移策略

### 6.1 历史数据回填

```python
# 创建表后，回填历史累计值
UPDATE plugins 
SET view_count = 0,  -- 无历史数据，从0开始
    comment_count = (
        SELECT COUNT(*) 
        FROM conversation_messages cm
        JOIN plugin_comment_threads pct ON cm.conversation_id = pct.conversation_id
        WHERE pct.plugin_id = plugins.id
    ),
    issue_count = (
        SELECT COUNT(*) 
        FROM plugin_issues 
        WHERE plugin_id = plugins.id
    );

# 回填作者统计
INSERT INTO author_global_stats (user_id, published_plugins, total_downloads, ...)
SELECT 
    author_id,
    COUNT(*),
    SUM(download_count),
    ...
FROM plugins
WHERE status = 'approved'
GROUP BY author_id;
```

---

## 7. 性能优化考虑

### 7.1 查询优化
- 使用物化视图或汇总表避免实时聚合
- 索引覆盖常见查询模式
- 分区大表（如 `plugin_view_logs` 按月分区）

### 7.2 写入优化
- 浏览日志批量插入（缓冲100条/秒）
- 使用 Redis 缓冲高频写入
- 异步更新统计计数器

### 7.3 缓存策略
- 概览页数据缓存5分钟
- 趋势图数据缓存1小时
- 使用 Redis 缓存热点插件的统计数据

---

## 8. 实现优先级

### Phase 1: 核心数据采集（第1周）
- [ ] 创建数据表（migration）
- [ ] 实现浏览量埋点
- [ ] 实现下载量记录（已有，确认逻辑）
- [ ] 实现评论/Issues 通知

### Phase 2: 聚合和展示（第2周）
- [ ] 实现每小时聚合任务
- [ ] 实现开发者概览 API 增强
- [ ] 前端概览页展示数据
- [ ] 实现标记已读功能

### Phase 3: 数据分析页面（第3周）
- [ ] 实现分析 API
- [ ] 前端数据分析页面
- [ ] 趋势图组件
- [ ] 按插件筛选功能

### Phase 4: 优化和监控（第4周）
- [ ] 性能优化
- [ ] 数据归档策略
- [ ] 监控和告警
- [ ] 数据质量校验

---

## 9. 风险和限制

### 9.1 历史数据缺失
- **问题**：浏览量从现在开始记录，无历史数据
- **缓解**：前端显示"数据采集中"，至少收集7天数据后再展示趋势图

### 9.2 高并发写入
- **问题**：热门插件的浏览日志可能造成写入压力
- **缓解**：使用 Redis 缓冲 + 批量写入 + 数据库连接池

### 9.3 数据一致性
- **问题**：实时统计可能与聚合表有延迟
- **缓解**：接受最终一致性，标注"数据更新时间"

### 9.4 隐私合规
- **问题**：记录IP地址和用户行为
- **缓解**：IP哈希存储 + 定期清理 + 隐私政策更新

# Changelog

## 2.2.2

- 修复首次配置和重新配置打开登录方式菜单时出现的步骤不存在错误。

## 2.2.1

- 登录菜单直接提供选项文字。即使 Home Assistant 仍缓存旧翻译，也能显示两个登录入口。

## 2.2.0

- 新增手机号短信登录和重新配置流程，保留手动填写令牌方式。短信登录仍需要小程序会话参数。
- 查询遇到会话过期时自动续期并重试一次。定时刷新与查询共享刷新锁，避免并发刷新覆盖新令牌。
- 移除刷新响应中令牌的调试输出。

## 2.1.1 (2026-11-01)

### 修复
- **Token 失效时日志刷屏**：`refresh-token` 失效（会话超时）是不可自愈的终态，
  但原实现里「整点刷新」和「每分钟紧急检查」各自打 ERROR，实测 **每分钟 6 行**，
  一小时 360+ 行，把 HA 的日志窗口（默认 100 行）完全占满，
  导致其它集成的真实故障被冲掉、无从排查。

  现在同一种失败**只在首次和每 30 分钟各报一次 ERROR**，其余降为 DEBUG；
  刷新成功时打一条「Token 已恢复（此前累计失败 N 次）」并复位计数。
  定时器的「开始刷新」「剩余 N 秒，立即刷新」也从 INFO 降为 DEBUG。

  实测：改动前 2 分钟 6+ 行 crcgas 日志，改动后 2 分钟 0 行。

## 2.1.0 (2026-09-21)

### 修复
- **统计重复累计**：月度统计导入对已存在月份改用 continue 跳过，
  以 recorder 数据库中的 last sum 作为初值，消除 sum 重复累计
- **statistics_meta 修正**：修复 has_mean/has_sum 为 null 的记录，
  并在启动 5 分钟后（recorder 编译完成）延时二次修正
- **bill_amount 兜底**：detail API 返回 0 时使用 revbl_amount 兜底

### 新增
- 24 个传感器的 state_class（MEASUREMENT/TOTAL），使长期统计正常生成
- 扫描周期 day/week/month 真正生效（原实现只有小时模式有效）

### 其他
- 全量文件与生产实测版对齐（api/config_flow/sensor_v1xx/前端卡片/中文文案）

## 2.0.7
- bootstrap CI + HACS validation workflow

## 2.0.6
- cold-start sum=0 fix for short-term statistic

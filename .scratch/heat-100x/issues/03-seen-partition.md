# 03: seen 落盘分区

**What to build:** seen 按 board 分区存放，启动和整轮只碰当轮需要的分区；内存占用不再随全库行数涨。

**Blocked by:** None (can start immediately).

**Status:** ready-for-agent

- [ ] 跨 board 全局去重语义不变，生命周期穷举检查全绿
- [ ] 启动加载时间有前后数字，内存占用只和当轮分区有关
- [ ] 旧库可迁移或兼容读取不断档

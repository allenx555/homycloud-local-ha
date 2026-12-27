# 已知问题与验证边界

## 基础 HA 镜像的 AWS CRT 导入异常

在隔离容器中观察到进程退出码 134。Python 栈位于 awscrt 导入，原生调用栈定位到 _awscrt.abi3.so 的 tree_jitter_get_root_seed 和 tree_jitter_initialize_once；组件版本为 awscrt 0.36.1。

对照：不安装本集成、不安装 DDS、不加载任何自定义原生库、不访问网关，仅在原始 HA 镜像导入 homeassistant.components.http.server，也复现相同退出。此前部分基线尝试成功，因此属于间歇性环境问题，不能简单归因为内存限额或 DDS。

同名 AWS-LC 源码中包含熵采集失败时的 abort 分支，但目前没有取得实际熵采集错误码，不对具体失败原因作进一步结论。参考：https://github.com/aws/aws-lc/blob/main/crypto/fipsmodule/rand/entropy/tree_drbg_jitter_entropy.c 。

本项目没有禁用随机数健康检查、替换 AWS 依赖或调整运行中的 HA 来规避问题。需要在受支持基础环境中继续做稳定性验证。通过的一次测试不能抵消这一已复现现象。

证据：ha-baseline-repeat.json（无 DDS 的对照）、import-order-probe.json（原生栈）、wheel-ha-debug.json（通过的一次独立实体检查）。

为隔离这个问题，配置条目测试夹具在没有配置云服务的临时 HA 中使用 botocore 的可选 CRT 回退（测试进程将 awscrt 标为不可用）。该措施只存在于测试工具，未加入集成或修改现用 HA。`config-entry-real-dds.json` 记录在这个前提下真实 DDS 的加载、状态、重载和卸载结果，不代表基础镜像的原生 SDK 异常已解决。

## DDS 打包基线

完整开发分支的 Python 绑定曾引用稳定 C 库没有导出的 dds_set_trace_sink。已改为配套稳定 11.0.1 源码，仅回移上游 Python 3.14 兼容补丁。当前候选版本为 11.0.1+homycloud.2，旧的 .1 构建不应安装。

新 wheel 已通过独立安装、消息类型构建、本地只读查询和 HA config/deps 加载检查。基础镜像的 AWS CRT 异常单独记录，不能将其误称为本集成已经解决的故障。

## 发布范围（0.3.x 历史记录）

当时的 wheel 仅验证 CPython 3.14 / aarch64 / musllinux 1.2。固定输入与构建步骤已提供，尚未进行两次独立构建的字节级摘要比较；不声称已证明字节级可复现。

0.3.0 已提供组件 Release 和 HACS 自定义存储库安装方式，并完成实际环境的旧 MQTT 接入迁移。manifest 的 requirements 仍为空，DDS 原生依赖不会自动安装；通用迁移／回滚工具、更多平台支持和全部真机控制验证仍未完成。组件发布不代表 DDS 运行时已完成公开分发。

## 当前边界

0.4.0 起发布的组件自带 ARM64 和 x86-64 运行时，范围限于 CPython 3.14 和 musllinux 1.2。只读握手仅证明本次有匹配的属性回复；没有响应时需检查网络、分区、设备 ID 或设备在线情况。配置向导不会从网关 IP 或云端自动提取这些家庭资料。实体数由清单决定，历史测试数字不应当作新安装的目标值。

1.0.0-rc.1 尚缺第二户真实验收。HAOS 的完整安装、HACS 在住户网络的实际下载、长时间断网恢复和各种固件差异仍需实测。不同网关的设备清单或分区不可互换。可选 Zigbee 回读未启用时不连接 MQTT。开启后，网关主动读取回复没有可靠的事务编号，可能影响显示，不能确认控制，详见[回读限制](ZIGBEE_READBACK.md)。

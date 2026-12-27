# HomyCloud

<img src="custom_components/homycloud_local/brand/icon.png" alt="HomyCloud" width="96">

宏云智能 Home Assistant 本地集成 · 源码版本 **0.5.0** · [下载发行版](https://github.com/allenx555/homycloud-local-ha/releases)

Home Assistant（HA）在本户局域网通过 DDS 与宏云原网关通信。无需重新配对设备，无需另装 MQTT Broker 或桥接容器，不使用宏云云端账号和 Token。本项目由社区维护，厂家未承诺协议兼容性。

## 能否直接使用

| 项目 | 已知范围 |
| --- | --- |
| 网关 | 开发依据为 CT-105H/WH-PL。其他型号和固件需逐户验证 |
| HA | Release ZIP 自带 CPython 3.14、musllinux 1.2、ARM64 与 x86-64 运行时。CI 覆盖 HA Container 2026.10.4 和 2026.12.2 的模拟接入，另在 2026.12.2 验证两个架构的原生库。尚未在两户真实住宅或完整 HAOS 安装流程中验收 |
| 网络 | HA 能与网关交换 DDS 发现和数据报文。首次建议同一局域网。向导使用私有网段 IPv4，复杂网络可导入已核实的 DDS XML |
| 家庭资料 | 需要本户的 DDS 分区、设备 ID 和通道定义。可向住户自己的安装维护方核实，或使用已有的本户配置。仅凭网关 IP 还不能列出全屋设备 |
| 使用边界 | 一个 HA 实例接入一个网关。首次添加只读，收到有效查询回复后才可确认。设备反馈需要与现场动作分别核对 |

**每户保存自己的清单。** 不要将分区、网关地址、设备 ID、房间名称或原始日志发到公开 Issue，也不要复制其他住户的配置。

## 安装

1. 打开 HACS → 自定义存储库，填写 `https://github.com/allenx555/homycloud-local-ha`，类别选择「集成」。
2. 下载 HomyCloud，选择支持本机的 [Release](https://github.com/allenx555/homycloud-local-ha/releases) 并重启 HA。0.4.0 起，无需另装 wheel。源码 ZIP 不含构建产物。
3. 手动安装时将 **`homycloud_local.zip`** 解压到 HA 配置目录的 `custom_components/homycloud_local/` 下，确认目录内直接包含 `manifest.json`、`__init__.py` 和 `_native/`。升级时先移出旧组件目录，避免遗留文件。
4. 打开 HA → 设置 → 设备与服务 → 添加集成 → **HomyCloud**。

### 首次接入

勾选「使用向导创建新清单」。填写网关内网 IP 和本户分区，再逐台填写设备 ID、名称和模板。多网卡环境可指定 HA 自己的局域网 IPv4。建议先用一块有明确灯路的面板试接。

已有清单时，保持创建选项关闭并填写相对于 HA 配置目录的路径。默认是 `homycloud_local/inventory.json`，独立于组件安装目录。向导只创建新文件，不覆盖已有清单。

确认页显示本次查询实际响应的设备数、属性数与拟创建的实体数。部分离线可以继续只读接入，零响应请检查分区、网卡、固件和清单。请住户手动操作一次面板，核对对应实体的开、关变化及相邻通道。

### 启用控制

在设备与服务的 HomyCloud 选项中开启控制，并**逐个勾选经过核实的实体**。推荐先选一路灯。每个面板的各路开关可分别授权，空调实体包含该空调的电源和已声明的模式、温度与风速，窗帘实体包括方向、位置和暂停。未选实体仍可读取，不得发送控制。清单变化后重载会使旧授权失效。命令需要反馈，超时和断线不自动重放。没有反馈的属性保持未知。

### 更换网关地址、清单或排查故障

打开集成菜单的「重新配置」。可填已有的新清单路径，或保留原路径并输入新的网关 IPv4。修改地址要求 XML 里仅有一个明确的 Peer。向导会预览实体变化，提交时短暂卸载集成并只读测试。成功后另存改过地址的清单，原件保留，授权清空。若新配置查询失败，会尝试恢复原配置。建议先保留原文件，避免在验证新路径前手工覆盖它。

诊断下载只汇总 Python 与运行时、平台实体数、可用设备数、授权数量和故障计数。集成返回的诊断不包含分区、原始 XML、地址、设备 ID、实体名称和属性值。分享前仍请核对 HA 自动附加的系统信息。

| HA 平台 | 实体 |
| --- | --- |
| Switch | 灯路、空调、新风和地暖电源 |
| Cover | 开、关、暂停和百分比。方向用 JSON 布尔值 `invert_position` 设置 |
| Climate | 根据设备能力显示温度、模式和风速 |
| Sensor | 温度和状态 |
| Number | 带范围及步长校验的数值 |
| Select | 枚举选项 |

窗帘长行程中，方向正确的运动反馈可确认已经开始移动，到位情况仍要看位置。取暖、空调模式和设定范围须按实际设备核对。倒计时和定时可用 HA 自动化实现，支持将已有辅助实体归到相应设备，见[清单说明](docs/INVENTORY.md)。

## 升级和回滚

- 升级请备份 HA 配置、实体和设备注册表、旧组件、私有清单和旧 DDS 运行时。离线运行 `python tools/check_inventory.py --inventory /private/inventory.json`。字段编号从 0 开始。0.3.1 起拒绝重复 ID、占位值和错误类型，特别是字符串 `"false"`。
- 从 0.3.x 或 0.4.x 升级后原全局控制不会自动授权给任何实体，请在选项中重新勾选。旧版手工安装的 DDS 可以留作回滚备份。依赖未发布的 `zigbee_readback` 的开发版请勿直接切换至 0.5.0。
- 重启后核对实体 ID、名称、区域、状态和自动化引用。回滚时恢复匹配版本的组件、清单和配置备份，如跨 Python 版本还要恢复相匹配的 HA 和依赖环境。
- 旧 MQTT 桥用户可使用 [export_inventory.py](tools/export_inventory.py) 和 [plan_migration.py](tools/plan_migration.py) 离线预检。请在实体和自动化验证完成后再自行决定是否停用旧接入。工具不会操作 HA 或删除 MQTT 数据。

## 开发和验证

[清单模板与排错](docs/INVENTORY.md) · [协议依据](docs/PROTOCOL.md) · [原生构建](packaging/BUILDING.md) · [发布流程](docs/RELEASING.md) · [已知限制](docs/KNOWN_ISSUES.md) · [路线图](ROADMAP.md)

```sh
python -m pip install packaging==25.0
python -m unittest discover -s tests -t . -v
python -m compileall -q custom_components tools tests
```

普通 Python 会跳过依赖 HA 的测试。CI 另在断网的 HA 容器中跑模拟配置和控制测试，并验证解压后的发布包能构建协议类型、在回环网卡创建只读参与者和释放资源。只读模式不会创建控制发送端。历史现场记录和模拟结果不能代替新住户的实机验收。

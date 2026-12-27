# 家庭设备清单

使用 HA 向导时，选择已确认的设备模板。向导不会推测住户所属分区、设备 ID 和通道顺序。设备 ID 应直接取自本户可信的安装资料或已有本地配置，不能用网关 IP、面板 MAC、Zigbee 地址或其他住户的 ID 代替。没有资料时请先向本户维护方核实。

## 从零离线生成

把 [home.example.json](../examples/home.example.json) 复制到自己的私有目录，替换所有示例值。文档专用网段和占位符故意无法通过校验。可选的 `interface` 为 HA 主机自己的局域网 IPv4。执行以下命令不需要 HA 或 DDS，也不会发送网络报文。

```sh
python tools/generate_inventory.py --source /private/home.json --output /private/inventory.json
python tools/check_inventory.py --inventory /private/inventory.json
```

生成器不覆盖文件。检查通过后，将清单放在 HA 配置目录下的 `homycloud_local/inventory.json`，使用导入流程。若要修改，先保留原件，生成到另一个文件，用离线预检和差异核对确认内容，再更新并重载集成。

1.0.0-rc.1 新建的清单包含整数 `schema_version`，当前为 `1`。旧版不含此字段的文件仍可导入，载入时不会改写文件。遇到更新的格式时先核对版本，不要直接删掉标记。

## 模板对照

| profile | 选择依据 |
| --- | --- |
| `switch` | 电源属性叫 `switch` |
| `panel_1` 至 `panel_4` | 编号灯路从 `switch_1` 连续排列，按实际路数选择 |
| `cover` | 使用 `percent_control` 和 `control`。方向反转使用 `"invert_position": true`，默认 false |
| `temperature` | 仅读取 `temp_current` |
| `thermostat` | 电源、当前温度和目标温度，无模式风速切换 |
| `ac` | 温控、制冷、制热、除湿、送风、自动、风速 |
| `ac_full` | 空调另带新风电源、风速、地暖电源和设定温度 |
| `thermostat_aux` | 温控、电源、目标温度传感器、新风和地暖电源 |
| `thermostat_full` | 上一组合另有新风风速和地暖温度设定 |
| `combo` | 组合面板含空调风速、模式及设定值状态 |
| `combo_no_target` | 组合面板不提供空调设定值 |
| `by_model` | 仅精确匹配已知型号标签。1键开关、2键开关、3键开关、窗帘电机各对应单一模板。温控面板必须手选 |

`python tools/check_inventory.py --profiles --inventory /private/inventory.json` 可统计与模板的字段、平台和温控标记完全匹配的设备数。它不会打印家庭资料，不会写入或授权控制。四路等模板是可选的字段组合，需要逐台核实。

0.5.0 起，将新文件放入 HA 配置目录后，可使用「重新配置」预览增加与移除数量。提交会清空控制权限并重载。新清单如更改了设备 ID、属性键或平台，可能会生成新的实体，请先备份并检查自动化。

候选版的变更预览统计设备或实体名称改变的实体数，以及实体选项、范围、窗帘方向和温控能力改变的实体数。两项可以重叠。仅修改网关地址时，这些数字可以全为零，重新配置成功后仍需重新授权。HA 注册表中由用户自定义的名称优先显示。

模板表示协议字段组合。每户均需核对，尤其是空调 16–30 ℃ 整度和组合面板地暖 16–35 ℃ 整度的范围。无法确认模式或控制范围时，只导入已确认的只读属性。模板和房间名称可改，设备 ID 和属性键决定历史实体身份。

## 高级清单

[原始结构示例](../examples/inventory.example.json) 显示了 `partition`、`dds_xml` 和 `devices` 的关系。只导入自己信任的本地 XML。CT 模板使用 domain 2031、端口基数 27710、DomainGain 0、SPDP 发现及显式 Peer。协议参数只对当前已知系列提供参考。

设备包含唯一 `id`、名称、可选型号和 `entities`。每个属性定义 `name` 与 `component`。设备需要查询额外字段时用 `query_keys` 显式列出。只读预检不会更改房间、注册表或真实设备。

从 0.3.1 起，可在指定设备添加 `"schedule_entities": ["input_datetime.example_ac_daily_on", "script.example_ac_start"]`。仅关联现有且不属于其他设备或配置条目的 YAML 辅助实体，支持 input_datetime、input_boolean、input_number、timer 和 script。它不会创建自动化或修改定时值。0.5.0 起，卸载时会在本次加载跟踪的范围内恢复原有归属和分类，不会强行解绑来源不明的历史关联。

## 常见故障

- **运行时缺失或平台不匹配**　检查是否下载了完整组件 Release、是否解压到正确层级、运行于哪个 Python 和 libc。安装前看 HA 运行环境，宿主机的系统名称无法代替容器内的检测。
- **未收到匹配响应**　检查本户设备 ID、分区、网卡路由和 DDS 报文可达性。多网卡可显式填写本机地址。不能据此确定设备离线或固件不支持。
- **部分设备或属性未知**　先核对模板和查询字段。不要用猜测的数值填补空调目标温度，不要把上次缓存当作新的控制反馈。
- **控制被拒绝**　确认日志中无配置错误，实体在线，清单和方向已核对，再进入选项授权。候选版还要等待首轮查询，核对目标通道的状态。仅相邻通道有响应时，无法对未确认的灯路新增授权。

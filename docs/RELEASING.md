# 按 tag 自动发布

推送版本 tag 会触发 `.github/workflows/release.yml`。工作流先执行源码测试和打包，再创建草稿 Release、上传并校验附件，最后发布。失败时不会把不完整附件作为正式 Release 发布。

## 发布命令

先把改动提交并推送到仓库，再在该提交上打 tag：

```sh
git push origin main
# 先等待 main 的 HA 测试与发布 ZIP 双架构测试通过；只对新版本打标签
git tag -a "$NEW_TAG" -m "HomyCloud $NEW_TAG"
git push origin "refs/tags/$NEW_TAG"
```

tag 必须以 `v` 开头并带完整三段版本号。例如 `v0.3.0` 发布正式版本，`v0.3.1-rc.1`、`v0.3.1-beta.1`、`v0.3.1-dev.1` 发布预发布版本。不要移动已经发布的 tag；修复后使用新版本号。

包内 `manifest.json` 的版本号取自 tag，并规范化为 HA 使用的 Python 版本格式，例如 `v0.3.1-rc.1` 对应 `0.3.1rc1`。CI 会核对规范化后的标签、源码 manifest 和 pyproject 中的版本。三者不一致会终止发布。工作流不会向源码分支回写版本号。

## Release 附件

- `homycloud_local.zip`：集成目录的内容，包含代码、协议结构、翻译和图标。
- `SHA256SUMS` 包含 ZIP、发布清单和独立 wheel 的 SHA256。
- `release-manifest.json`：版本、tag、源码提交、包内文件列表与摘要。

手动安装时，应将 ZIP 内容解压到 HA 配置目录的 `custom_components/homycloud_local/`，不要直接解压到配置根目录。已有私有设备清单不在发布包中。

0.4.0 起，发布 ZIP 内含匹配的 CycloneDDS 原生库和绑定。CI 还发布两个独立 wheel 便于开发验证，普通安装无需单独下载。参见[依赖构建说明](../packaging/BUILDING.md)。早期 0.3.x ZIP 不含运行时。

## 检查与重跑

普通 `main` 提交、PR 和手动运行也会执行测试和打包，并保留 14 天的 Actions 构建附件，但不会创建 Release。因此可以先确认分支上的打包检查成功，再推送版本 tag。

同一 tag 重跑时，可以补全未发布的草稿。如果已经发布，则只核对附件摘要；摘要不同会失败，不覆盖已发布内容。

Release 发布使用 GitHub 自动提供的 `GITHUB_TOKEN`，只给发布 job `contents: write` 权限，不需要另建个人 Token。仓库需要允许 GitHub Actions 运行；组织策略仍可能限制写权限。

本地复现打包：

```sh
python -m pip install packaging==25.0
python tools/fetch_runtime.py --output local/wheels-ci
python tools/build_release.py --tag v1.0.0-rc.1 --wheel-dir local/wheels-ci --output local/release-check
```

输出目录必须不存在。这个命令只生成本地文件，不上传、创建 tag 或发布 Release。

参考：[GitHub 工作流触发方式](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow)。

## 候选版验收

1. 正式标签前核对同一提交在两个 HA 版本的模拟配置、工作线程和重连测试。两个 CPU 架构还需在断网 HA 镜像里从解压的 ZIP 加载原生库，使用回环网卡收发查询和模拟回复，核对不创建控制发送端。
2. `packaging/upgrade-fixtures.json` 按顺序锁定历史版本的 ZIP 摘要。`tools/ha_upgrade_probe.py` 在 x86-64 容器中为组合面板和单传感器创建两个临时配置，逐版启动独立进程，回到 0.5.0 后再升级。它使用模拟 DDS，比较配置条目、实体 ID、唯一标识、自定义名称、区域、设备关联与清单摘要。
3. 预发布后从 GitHub 再次下载附件，核对摘要、标签、源码提交和预发布标记。确认 GitHub 最新正式版仍指向 0.5.0。第二户未验收时只发布候选版。[试点记录](PILOT.md) 保留在住户本地，对外只使用汇总结果。

## HACS

根目录 `hacs.json` 指定 `zip_release: true` 和 `filename: homycloud_local.zip`，HACS 从 Release 下载组件附件。发布前同步源码 manifest 和 pyproject 的版本号；首次安装需自行准备本户资料并通过只读握手，详见 README。HACS 配置要求参考 [官方文档](https://www.hacs.xyz/docs/publish/integration/)。

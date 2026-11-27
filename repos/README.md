# Code snapshots

把只读代码仓库快照放在这里，或让 install.sh 探测本机已有的目录。
Worker 只会读这个目录，不会修改它。

推荐结构：

```
repos/
  README.md            # 仓库索引说明
  _repos_index.json    # 可选，仓库名到路径的索引
  crm/hplus/           # 各服务仓库
  交易财务/user-order/
```

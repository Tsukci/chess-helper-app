# 回滚说明
- 原始模型备份于本目录；被替换前 app/models 内容与此一致。
- 代码基线 HEAD: 06b70c095a40e0f5eba29feb8b25a6e982c61dfe (已推送到 origin/main)。
- 回滚步骤:
  1. 把 backup/*.onnx 与 *.json 拷回 app/models/ 覆盖。
  2. 代码回滚: git checkout 06b70c095a40e0f5eba29feb8b25a6e982c61dfe -- app
  3. 重启助手即可。
- 训练产物只写 retrain/；未通过验证不覆盖 app/models。

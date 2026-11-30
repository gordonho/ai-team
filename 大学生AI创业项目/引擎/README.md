# 判定引擎 v0

## 铁律

1. **代码里不许出现任何学校名。** 出现就是 bug。
2. **每条结论必须带条款编号。** 指不出编号的判定不出。
3. **判不了一律存疑。** 绝不猜。
4. **单据没填 ≠ 合规。** 未填字段一律存疑，不默认成「有」。
5. **参数残缺时判定不成立。** 缺标准 ≠ 无限制，也 ≠ 0。

## 四档结论

- **可报** — 证据齐、规则明
- **不可报** — 规则明、证据指向违规
- **存疑** — 证据不足（缺发票要素、职级没映射、参数缺失）
- **未明示** — 制度确实没写（不是证据不足，也不是违规）

第四档是 7 省实测后加的：贵州明确排除网约车，其余 6 省只管「出租小汽车」，
网约车既没允许也没禁止。把这种空白判成「不可报」或「可报」都是错的。

## 本地跑

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cd site && ../.venv/bin/gunicorn config.wsgi:application --bind 127.0.0.1:8000
```
打开 http://127.0.0.1:8000

命令行：`python3 检查.py 样例单/样例1-正常.csv 参数-安徽师大-v1.json`

## Docker 部署

```sh
export DJANGO_SECRET_KEY=$(python3 -c "import secrets;print(secrets.token_urlsafe(50))")
./构建镜像.sh          # 自动从可用镜像源取基础镜像再 build
docker run -d --name tripcheck -p 8000:8000 \
  --read-only --tmpfs /tmp:size=64m \
  --security-opt no-new-privileges \
  -e DJANGO_SECRET_KEY="$DJANGO_SECRET_KEY" \
  tripcheck:latest
curl http://127.0.0.1:8000/healthz
```

**本机 Docker Hub 不通**（daemon.json 里四个 mirror 全部失效，无代理）。
`构建镜像.sh` 默认走 `docker.1ms.run` 拉基础镜像，可用 `MIRROR=` 覆盖。
镜像内 gunicorn 的 control socket 指到 `/tmp`——只读根文件系统下默认的
`~/.gunicorn` 不可写，会报 `Read-only file system`。

已实测：容器 healthy，`/healthz` 200，上传样例单出「4 可报 / 2 存疑 / 1 不可报」，
内存占用 77 MiB。

非 root 运行（uid 10001）、只读根文件系统、`no-new-privileges`、64M tmpfs、
内置 healthcheck + restart。密钥全部走环境变量，不写进镜像。

## 目录

```
check.py              规则核心，四档结论
parse.py              读 CSV / Excel 报销单，表头同义词归并
参数残缺.py           参数表自检，说出缺什么
检查.py               命令行入口
自测.py               8 个用例
site/                 Django 工程（config + trips）
   trips/services.py  引擎与 Django 的唯一桥接层，引擎不复制
   trips/views.py     单页视图 + /healthz
Dockerfile            python:3.12-slim + gunicorn，非 root
docker-compose.yml    端口 8000，只读挂载，健康检查
模板样本/             报销单两代结构说明（新版结构化 / 旧版手工单）
样例单/               两份样例（正常 / 缺字段）
参数示例.json         参数表格式样板
参数-安徽师大-v1.json  36 条全国表（一省一价）
```

## 局限

- 只读 CSV/XLSX，读不了 PDF 扫描件和照片
- 交通工具等级表未进参数结构，只能标存疑
- 旺季上浮未实现（需月份参数）
- 报销时限只标存疑，未真正比对日期
- 城市级查询未实现：参数表用计划单列市时，需先查计划单列市再查省份

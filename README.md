# 小红书聚光 Marketing API

脚本：[xhs_juguang.py](./xhs_juguang.py)

仅依赖 Python 3.10+ 标准库，不需要安装第三方包。

## 1. 发起授权

```powershell
python .\xhs_juguang.py auth-url
```

在浏览器打开输出地址并完成授权。聚光会跳回已配置的
`http://service/api/apiManage`，服务端必须记录并校验发起授权时的 `state`。

如果拿到的是完整回调 URL，可解析出授权码：

```powershell
python .\xhs_juguang.py parse-callback 'http://service/api/apiManage?auth_code=xxx&state=abcd'
```

## 2. 换取 Token

不要把 Secret 写在命令行历史中，推荐使用环境变量：(此处先写死了)

```powershell
$env:XHS_APP_SECRET='ArgGiFZaKoMsh9Y4'
python .\xhs_juguang.py exchange-token '回调中的auth_code'
```

请安全保存响应中的 `access_token`、`refresh_token` 和
`approval_advertisers[].advertiser_id`。授权码有效时间很短，应在回调服务中立即换取 Token。

## 3. 查询创意层级实时数据

```powershell
$env:XHS_ACCESS_TOKEN='你的AccessToken'
```
```angular2html
$env:XHS_ADVERTISER_ID='授权响应中的广告主ID'
```
```angular2html
python .\xhs_juguang.py report `
  --start-date 2026-08-04 `
  --end-date 2026-08-04 `
  --page-size 100 `
  --creativity-filter-state 2
```

查询成功后会按广告主 ID 建立子目录，并生成两份文件：

```text
output/
└── 392833/
    ├── creativity_realtime_2026-08-04_2026-08-04.json
    └── creativity_realtime_2026-08-04_2026-08-04.csv
```

JSON 保留接口完整原始响应；CSV 将 `creativity_dtos` 中的创意明细展平，嵌套字段使用点号连接。
可通过 `--output-dir` 指定其他输出目录：

```powershell
python .\xhs_juguang.py report --output-dir .\reports
```

按消耗降序查询的示例：

```powershell
python .\xhs_juguang.py report --sort-column cost --sort desc
```

`sort-column` 的可选值请以聚光文档的 column 字段附录为准。

## 4. 定向推词：以词推词

使用一个种子关键词获取推荐词：

```powershell
$env:XHS_ACCESS_TOKEN='你的AccessToken'
$env:XHS_ADVERTISER_ID='授权响应中的广告主ID'

python .\xhs_juguang.py keyword-recommend '防晒霜' --rank 1
```

查询结果独立保存在 `keyword_output`，并按广告主 ID 建立子目录：

```text
keyword_output/
└── 392833/
    ├── keyword_recommend_防晒霜_2026-08-04_15-30-00.json
    └── keyword_recommend_防晒霜_2026-08-04_15-30-00.csv
```

以词推词接口本身没有开始、结束日期参数，因此文件名使用实际查询时间点作为时间窗口标识。
JSON 保留完整响应；CSV 提取 `data.word_list`，包含关键词、竞争指数、推荐理由、市场出价、月均搜索指数和来源等字段。

可筛选推荐理由或修改独立输出目录：

```powershell
python .\xhs_juguang.py keyword-recommend '防晒霜' `
  --reason '高点击' `
  --output-dir .\keyword_output
```

`--output-dir` 只需要指定根目录，脚本会自动追加当前广告主 ID。多个广告主的数据不会相互覆盖。

排序参数：`1` 月 PV 降序、`2` 月 PV 升序、`3` 竞争指数降序、`4` 竞争指数升序。

## 5. 刷新 Token

```powershell
$env:XHS_REFRESH_TOKEN='最近一次返回的RefreshToken'
python .\xhs_juguang.py refresh-token
```

刷新成功后，应同时替换 Access Token 和 Refresh Token，不能继续使用旧的 Refresh Token。

## 接口信息

- API 网关：`https://adapi.xiaohongshu.com/api/open`
- 换取 Token：`POST /oauth2/access_token`
- 刷新 Token：`POST /oauth2/refresh_token`
- 创意层级实时数据：`POST /jg/data/report/realtime/creativity`
- 定向推词-以词推词：`POST /jg/keyword/common/recommend`
- 业务接口鉴权请求头：`Access-Token`

生产环境需要将 Token 加密保存，并避免在日志中打印 Secret、Access Token 或 Refresh Token。

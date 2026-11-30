# 北海道大学 Transformer型AI — データ補完
論文: https://eprints.lib.hokudai.ac.jp/repo/huscap/all/91930/Takumi_Yoshida.pdf

既存原本は変更しない。公開リポジトリに秘密鍵・認証情報を保存しない。
第一段階は取得元の小規模検証。データの利用条件・robots.txtを遵守し、アクセス拒否や429で中止する。
- 2021–2022年の履歴不足: 過去開催結果詳細および事前予想のリンクを確認。
- H/S/B: 結果詳細の明示列のみ使用。空欄とゼロを区別。現在レースの結果は入力に使用しない。
- 競走得点: KEIRIN.JPの年別概定番組表。平均点と獲得点の区別、開催形式と日目の照合が必要。
- バンク: 周長・みなし直線・カント。改修前後、代替開催の区別を確認するまで過去に適用しない。
- 選手ID: 公式登録番号と検証済み対応のみ採用。画像名の番号は候補であり公式IDと断定しない。
- 既存データ: https://github.com/yuhevita-wq/keirin-data-hub/blob/main/config/data_catalog.json
初回のActionsは取得元の検証用。全件取得や学習成功を意味しない。

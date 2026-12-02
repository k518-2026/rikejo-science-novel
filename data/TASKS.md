# 📋 分散ローカルLLM 自動作業リスト (`rikejo-science-novel`)

- **会話ID**: `03e1e31e-29c5-4db4-b211-06e49e17b8bd`
- **最終同期日時 (JST)**: `2026-12-01T09:00:02`
- **進捗サマリー**: 全 **154** 話 （完了: **154** / 挿絵待ち: **0** / **PC起動時実行キュー(`queued`)**: **0** / プロット作成済: **0** / 未着手待機: **0**）

## 🖥️ 各ローカルLLMサーバーの役割分担（メインPC電源オフ時も各ノード単体で自律実行）

| 優先順 / 担当 | サーバー名 (IP) | 使用モデル / API | 担当エピソード・単体自律動作 |
|:---|:---|:---|:---|
| **プライマリ執筆 (`rtx5060lp`)** | `http://rtx5060lp:11434` (`192.168.128.62`) | Ollama `qwen3.5:9b` × `shosetsu` (`think: false`) | **偶数話メイン**（繊細で叙情的な青春科学ノベル調・単体起動時にGitHubから偶数話または停止中ノード分を取得して執筆） |
| **セカンダリ執筆 (`sff7020`)** | `http://sff7020:1234` (`192.168.128.16`) | LM Studio `google/gemma-4-26b-a4b-qat` (`reasoning_effort: none`) | **奇数話メイン**（知的スリルと煽りの効いたドラマチック展開・単体起動時にGitHubから奇数話または停止中ノード分を取得して執筆） |
| **挿絵＆Web公開 (`kenomac-mini`)** | `http://kenomac-mini:7860` (`192.168.128.59`) | Draw Things `FLUX.2 [klein] 4B` + Ollama `gemma4:12b` | **全話の挿絵生成**（単体起動時にGitHub上の `pending_illustration` 原稿を検出して挿絵生成＆GitHub Pages更新） |

## 🚀 GitHubから読み取って実行するタスクキュー (`queued` / 未完了タスク一覧)

| 話数 | タスクID | タイトル | 学部・研究室 | 状態 (`status`) | 次回担当ライター (交互割当) |
|:---:|:---|:---|:---|:---:|:---|
| - | - | （全エピソード完了済み・次回起動時に新規テーマ自動生成） | - | Completed | `sff7020` / `rtx5060lp` |

## ✅ 完了済みエピソード（最新10件）

| 話数 | タスクID | タイトル | 執筆担当ノード | 執筆日 | 校閲 (`sff7020`) | 挿絵 (`kenomac-mini`) |
|:---:|:---|:---|:---:|:---:|:---:|:---:|
| #149 | `ep149-crystal-liquid-crystals-nematic-order-spatial-dynamics` | 無秩序な液体の中に隠された幾何学の美――液晶のネマチック構造と空間ダイナミクス | `rtx5060lp` | 2026-11-30 | 未校閲 | 🎨 (kenomac-mini) |
| #148 | `ep148-coulomb-blockade-quantum-dot-qpc-sensor-nanofluidics` | 電子の流れに立ち塞がる壁――クーロンブロックとナノ流体計測の攻防 (Coulomb Blockade and Nanofluidic Sensing) | `rtx5060lp` | 2026-11-30 | 未校閲 | 🎨 (kenomac-mini) |
| #147 | `ep147-topological-photonics-laser-cavity` | 光が回り込む円環――トポロジカルフォトニクスとレーザー空腔の美学 | `rtx5060lp` | 2026-11-30 | 未校閲 | 🎨 (kenomac-mini) |
| #146 | `ep146-quantum-lidar-spatial-temporal-interferometry-navigation` | 時空に刻む光の紋様――量子LiDARと空間干渉計によるナビゲーション | `rtx5060lp` | 2026-11-28 | 未校閲 | 🎨 (kenomac-mini) |
| #145 | `ep145-spontaneous-symmetry-breaking-crystal-growth-ferroelectric-polarization` | 結晶内部で踊る対称性の破れ――スピングラスと強誘電体の自発的分極 (Spontaneous Symmetry Breaking in Ferroelectrics) | `rtx5060lp` | 2026-11-28 | 未校閲 | 🎨 (kenomac-mini) |
| #144 | `ep144-non-linear-dynamics-lock-in-chaos-synchronization` | 嵐の中のダンス――カオス同期と非線形ダイナミクスの美学 | `rtx5060lp` | 2026-11-28 | 未校閲 | 🎨 (kenomac-mini) |
| #143 | `ep143-digital-twin-neural-network-simulation-climate-modeling` | デジタルツインでシミュレーションする気象の未来――ニューラルネットワークと機械学習による環境予測 (リアルタイムデータ解析とAIモデル構築) | `rtx5060lp` | 2026-11-27 | 未校閲 | 🎨 (kenomac-mini) |
| #142 | `ep142-graphene-hall-effect-quantum-materials-display-battle` | 二重層のグラフェンが放つ異常ハル効果――二次元物質科学と文化祭出展バトル (半導体ではなく金属のように振る舞う不思議な材料を巡る対決) | `rtx5060lp` | 2026-11-27 | 未校閲 | 🎨 (kenomac-mini) |
| #141 | `ep141-kelvin-scale-thermal-equilibrium-energy-transfer` | 熱平衡の境界で描く絶対零度の謎――ケルビンスケールとエネルギー保存則の実験室探偵 (温度計がなぜ壊れたのか、という日常トラブルを解決する物理実験) | `rtx5060lp` | 2026-11-27 | 未校閲 | 🎨 (kenomac-mini) |
| #140 | `ep140-bioorthogonal-chemistry-in-vivo-copper-free-click` | 生きた細胞を傷つけずに結ぶ絆――生体内生体直交クリック化学と分子追跡 | `rtx5060lp` | 2026-11-26 | 未校閲 | 🎨 (kenomac-mini) |

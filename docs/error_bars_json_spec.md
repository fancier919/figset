# エラーバー JSON 仕様書（`figset` 連携用）

Excel 側から出力するグラフ JSON において、系列ごとのエラーバー情報（`ErrorBars`）を渡すための推奨構造とルールをまとめた仕様書です。

> **注記**: 既存の JSON（`ErrorBars` キーを含まないデータ）は従来どおりそのまま読み込めます。エラーバーが無い系列や軸ではキー自体を省略してください。

---

## 1. 配置場所

既存の `Values` / `XValues` / `DataLabels` / `Trendlines` と同じ階層、**`Serieses.<系列名>.ErrorBars`** に配置します。

```json
{
  "Serieses": {
    "系列1": {
      "Name": "系列1",
      "XValues": [1, 2, 3],
      "Values": [10, 20, 30],
      "ErrorBars": {
        "Y": { ... },
        "X": { ... }
      }
    }
  }
}
```

---

## 2. 軸キーのルール（`"Y"` / `"X"`）

| キー | 対象データ | 補足 |
| :--- | :--- | :--- |
| `"Y"` | `Values`（値側） | **横棒グラフ（`xlBar*`）であっても、`Values` 側の誤差は `"Y"` に格納してください。** `figset` 側がグラフ種別に応じて縦／横方向へ自動マッピングします。 |
| `"X"` | `XValues`（散布図等の X 値側） | 不要な場合は省略可能です。 |

---

## 3. キー一覧

各軸（`"Y"` / `"X"`）オブジェクト内のプロパティです。不要な項目はすべて省略できます。

| キー | 型 | 省略時の既定値 | 説明 |
| :--- | :--- | :--- | :--- |
| `Visible` | `bool` / `"msoTrue"` / `"msoFalse"` | データキーがあれば `true`、無ければ `false` | エラーバーを表示するかどうか。 |
| `Mode` | `"delta"` / `"bounds"` / `"fixed"` / `"percent"` | キー名から自動判別（下記参照） | 誤差の指定方式。省略時は `Max`/`Min` があれば `"bounds"`、`Plus`/`Minus` があれば `"delta"`、`Value` のみなら `"fixed"` と判定します。 |
| `Include` | `"both"` / `"plus"` / `"minus"` | `"both"` | 描画する側。Excel 定数文字列（`"xlErrorBarIncludeBoth"` / `"xlErrorBarIncludePlusValues"` / `"xlErrorBarIncludeMinusValues"`）も許容します。 |
| `Plus` | `list[number \| null]` | `[]` | `Mode="delta"` 用の上側（＋側）の**幅**。**正の数**で指定。`Values`（または `XValues`）と同じ順序・要素数。 |
| `Minus` | `list[number \| null]` | `Plus` と同値 | `Mode="delta"` 用の下側（－側）の**幅**。**正の数**で指定。上下対称なら省略可能です。 |
| `Max` | `list[number \| null]` | `[]` | `Mode="bounds"` 用の上限の**絶対値**。データ値と同じ座標系で指定します。描画時に `plus = max(0, Max - v)` へ自動変換されます。 |
| `Min` | `list[number \| null]` | `[]` | `Mode="bounds"` 用の下限の**絶対値**。データ値と同じ座標系で指定します。描画時に `minus = max(0, v - Min)` へ自動変換されます。 |
| `Value` | `number` | `0` | `Mode="fixed"` では全点共通の固定幅、`Mode="percent"` では百分率（例: `5.0` は `±5%`）。 |
| `Cap` | `bool` | `true` | 端点のキャップ（ひげ線）を表示するか。`"EndStyle": "xlCap" \| "xlNoCap"` も許容します。 |
| `Color` | `string` (`"#RRGGBB"`) | 系列と同色 | エラーバーの色。既存の `Format.Line.ForeColor.RGB`（整数）形式も許容します。 |
| `LineWidth` | `number` | `1.0` | エラーバーの線幅（pt）。既存の `Format.Line.Weight` も許容します。 |

---

## 4. 欠損・エッジケースの扱い

- **配列長**: `Plus` / `Minus` / `Max` / `Min` は、対応するデータ配列（`Values` または `XValues`）と要素数を一致させるのが原則です。
  - 不足している末尾要素は `0`（描画なし）として扱います。
  - 超過した要素は無視されます。
- **欠損点・誤差なしの点**: `null` または `0` を入れておけば、その点にはエラーバーを描画しません。
- **非対称・片側指定（`bounds`）**:
  - `Max` と `Min` の片方だけ指定（または片方を `null`）した場合、指定されている側のみ描画します。
  - データ値 `v` に対して `Max < v` または `Min > v` となっていても負幅にはならず、`0` に安全にクランプします。
- **非対称・片側指定（`delta`）**:
  - `Include: "plus"` または `"minus"` を指定すると、反対側の幅は `0` として描画されます。
  - `Include: "both"` のまま `Minus` に `0` / `null` を入れた点も、上側だけ描画されます。

---

## 5. JSON 記述例

### 例 1: ±差分（`delta`）— 最小構成

非対称の例：

```json
"ErrorBars": {
  "Y": {
    "Visible": true,
    "Plus": [1.2, 0.8, 1.5],
    "Minus": [1.0, 0.8, 1.2]
  }
}
```

上下対称（`Minus` 省略）の例：

```json
"ErrorBars": {
  "Y": {
    "Visible": true,
    "Plus": [1.2, 0.8, 1.5]
  }
}
```

### 例 2: 上下限（`bounds` / Min・Max 絶対値）— 最小構成

たとえば `Values: [10, 20, 30]` に対して、実測の下限・上限や 95% 信頼区間をそのまま渡せます：

```json
"ErrorBars": {
  "Y": {
    "Visible": true,
    "Max": [11.2, 20.8, 31.5],
    "Min": [8.8, 19.2, 28.5]
  }
}
```

### 例 3: 固定値 / 比率（`fixed` / `percent`）— 最小構成

固定値（全点 `±1.5`）：

```json
"ErrorBars": {
  "Y": {
    "Visible": true,
    "Mode": "fixed",
    "Value": 1.5
  }
}
```

比率（全点 `±5%`）：

```json
"ErrorBars": {
  "Y": {
    "Visible": true,
    "Mode": "percent",
    "Value": 5.0
  }
}
```

### 例 4: 散布図での `Y` + `X` 併用＋見た目指定（フル例）

```json
"ErrorBars": {
  "Y": {
    "Visible": true,
    "Mode": "bounds",
    "Include": "both",
    "Max": [11.2, 20.8, 31.5],
    "Min": [8.8, 19.2, 28.5],
    "Cap": true,
    "Color": "#334155",
    "LineWidth": 1.0
  },
  "X": {
    "Visible": true,
    "Mode": "delta",
    "Include": "both",
    "Plus": [0.2, 0.2, 0.3],
    "Minus": [0.2, 0.2, 0.3],
    "Cap": false
  }
}
```

---

## 6. Excel 側抽出時の対応メモ

### `.xlsx` 内 `xl/charts/chart*.xml` の `<c:errBars>` から抽出する場合

| XML 要素 | JSON キー | 変換ルール |
| :--- | :--- | :--- |
| `<c:errDir val="y\|x"/>` | `"Y"` / `"X"` | `"y"` → `"Y"`、`"x"` → `"X"`（省略時はグラフ種別に応じて値側 `"Y"`） |
| `<c:errBarType val="both\|plus\|minus"/>` | `"Include"` | 値をそのまま `"both"` / `"plus"` / `"minus"` へ |
| `<c:errValType val="cust"/>` | `"Mode": "delta"` | `<c:plus>` / `<c:minus>` の配列を `"Plus"` / `"Minus"` へ |
| `<c:errValType val="fixedVal"/>` | `"Mode": "fixed"` | `<c:val val="..."/>` を `"Value"` へ |
| `<c:errValType val="percentage"/>` | `"Mode": "percent"` | `<c:val val="..."/>` を `"Value"` へ |
| `<c:errValType val="stdDev\|stdErr"/>` | `"Mode": "fixed"` または `"delta"` | Excel の算出値・定義済みの標準偏差／標準誤差を数値化して `"Value"` または `"Plus"` / `"Minus"` 配列として出力 |
| `<c:noEndCap val="1"/>` | `"Cap": false` | 要素なし、または `val="0"` の場合は `true` |

> **VBA COM（`Series.ErrorBars`）利用時の注意**:
> Excel VBA の `Series.ErrorBars` オブジェクトは、`HasErrorBars`・`EndStyle`・`Format.Line` 等の書式情報しか読み取れず、誤差値や参照セル範囲を取得する API を持っていません。そのため、誤差値まで自動取得する場合は `.xlsx` 内の `xl/charts/chart*.xml` を直接解析する構成が推奨です（書式のみ VBA で取得し、誤差値は `figset` 側の UI で入力・貼付する運用も可能です）。

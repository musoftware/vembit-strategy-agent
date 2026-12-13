# Vembit Strategy Agent

## بالعربي

أداة تعليمية بتحوّل وصف استراتيجية من ست جُمل إنجليزية بصيغة محددة إلى ملف JSON تقدر تراجعه وتعدّله قبل التشغيل. بعدها بتعيد تشغيل بيانات أسعار من ملف CSV محلي وبتسجّل قرار كل شمعة: شراء أو بيع أو انتظار، مع السبب والرصيد وقيمة المحفظة الافتراضية.

**محاكاة فقط.** مفيش أوامر حقيقية، ولا فلوس حقيقية، ولا اتصال ببورصة أو بمصدر أسعار حي. بيانات المثال اصطناعية. ده مشروع مستقل ومش تابع لمنصة Vembit، والنتيجة مش دليل على أداء التداول الحقيقي.

### التشغيل

محتاج Python 3.10 أو أحدث. مفيش مكتبات إضافية.

```sh
python strategy_agent.py parse examples/strategy.txt > reviewed-rules.json
```

افتح `reviewed-rules.json` وراجع القواعد. `entry` و`exit` هما عدد الشموع في المتوسط المتحرك؛ باقي القيم نسب مئوية مكتوبة كنص، مثل `"1.5"`. بعد المراجعة، شغّل المثال:

```sh
python strategy_agent.py replay reviewed-rules.json examples/prices.csv --reviewed > decisions.jsonl
python -m unittest discover -s tests -v
```

لو هتستخدم أسعارك، رأس الأعمدة لازم يبقى `timestamp,close`. اكتب وقت كل شمعة مع المنطقة الزمنية، مثلاً `2026-01-05T09:00:00Z`، ورتّب الأوقات من الأقدم للأحدث من غير تكرار. الرصيد الافتراضي الابتدائي 10000، وتقدر تغيّره بـ `--starting-cash`.

### أصعب القرارات في التنفيذ

- **الغموض:** الأداة بترفض أي صياغة مش مدعومة بدل ما تخمّن شرط دخول أو خروج. الجُمل الستة في `examples/strategy.txt` هي الصيغة المدعومة. غيّر الأرقام، وراجع ملف القواعد قبل المحاكاة.
- **توقيت الإشارة:** المقارنة بتستخدم إغلاق الشمعة ومتوسطها والشمعة اللي قبلها، من غير أي أسعار من المستقبل. المحاكاة بتفترض تنفيذ فوري على سعر الإغلاق، وده تبسيط، مش سعر مضمون في السوق.
- **حجم الصفقة:** الأداة بتختار أقل حجم تسمح به ميزانية المخاطرة، وسقف الصفقة، والرصيد الافتراضي. لو السعر قفز بعد مستوى وقف الخسارة، التنفيذ المحاكى بيكون بسعر الإغلاق المتاح، والخسارة ممكن تعدّي الميزانية.

المحاكاة لمركز شراء واحد في أصل واحد، من غير بيع على المكشوف أو رافعة. وقف الخسارة وجني الربح بيتقاسوا عند الإغلاق فقط. مفيش رسوم أو انزلاق سعري أو حركة داخل الشمعة. لو فيه مركز مفتوح في آخر الملف، بيتقيّم بسعر آخر إغلاق من غير بيع إجباري.

## English

An educational tool that converts six controlled-English strategy sentences into editable JSON. Review the rules before replaying a local price CSV. The runner logs a buy, sell, or hold decision for every bar, including its reason, simulated cash, and equity.

**Paper simulation only.** No real orders, funds, exchange connection, or live price feed. The sample data is synthetic. This independent project is not affiliated with Vembit, and its output is not evidence of real trading performance.

### Run it

Use Python 3.10 or later. No extra dependencies.

```sh
python strategy_agent.py parse examples/strategy.txt > reviewed-rules.json
```

Open `reviewed-rules.json` and check the rules. `entry` and `exit` are SMA windows in bars. The other values are percentages written as strings, such as `"1.5"`. Once reviewed:

```sh
python strategy_agent.py replay reviewed-rules.json examples/prices.csv --reviewed > decisions.jsonl
python -m unittest discover -s tests -v
```

Use your own CSV with the header `timestamp,close`. Use timezone-aware timestamps such as `2026-01-05T09:00:00Z`, in strictly increasing order. Starting paper cash defaults to 10000 and can be set with `--starting-cash`. The JSON Lines log has one decision per bar followed by a summary. Decimal values are strings to preserve precision.

### What was hard to get right

- **Ambiguity:** The parser rejects unsupported wording rather than guessing when to enter or exit. `examples/strategy.txt` shows the six supported sentences. Change the numbers, then inspect the JSON before replay.
- **Signal timing:** A crossover compares the current and previous close against their own moving averages, without reading future bars. Fills at the signal bar's close are an optimistic simplification, not prices you can count on in a live market.
- **Position sizing:** Size is the smallest amount allowed by the risk budget, position cap, and available paper cash. The risk budget uses the distance to the stop, but a gap through that stop can produce a larger simulated loss: it fills at the observed close rather than the stop price.

The model holds at most one long position in one asset, with no shorting or leverage. Stops and targets are checked at close only. Fees, slippage, and intrabar moves aren't modeled. Any open position at the end is marked at the final close rather than force-closed.

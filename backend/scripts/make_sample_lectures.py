"""Create two realistic sample lecture PDFs (English + German) for trying LectureForge.

    python scripts/make_sample_lectures.py ./samples

The English deck contains formulas, a table, a chart image (figure -> vision model) and one scanned page
(image only -> vision model); the German deck exercises multilingual retrieval.
"""

from __future__ import annotations

import io
import math
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

SLIDE = """#set page(width: 25.4cm, height: 14.29cm, margin: (x: 1.6cm, y: 1.2cm),
  footer: context [#set text(9pt, fill: luma(120)); #h(1fr) #counter(page).display()])
#set text(size: 17pt, font: ("Libertinus Serif", "DejaVu Sans"))
#show heading.where(level: 1): it => block(below: 0.8em, text(26pt, fill: rgb("#1e3a8a"), it.body))
"""


def _font(size: int):
    for name in ("DejaVuSans.ttf", "arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def loss_chart() -> bytes:
    w, h = 1000, 600
    img = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(img)
    f, fs = _font(26), _font(22)
    x0, y0, x1, y1 = 110, 60, 950, 520
    d.line([(x0, y1), (x1, y1)], fill="black", width=3)
    d.line([(x0, y0), (x0, y1)], fill="black", width=3)
    d.text((w // 2 - 60, y1 + 30), "Epoch", fill="black", font=f)
    d.text((10, y0 - 40), "Training loss", fill="black", font=f)
    curves = [("lr = 0.001 (too small)", "#2563eb", lambda t: 2.3 - 0.6 * t),
              ("lr = 0.1 (good)", "#16a34a", lambda t: 0.2 + 2.1 * math.exp(-4 * t)),
              ("lr = 1.0 (too large)", "#dc2626", lambda t: 1.6 + 0.7 * math.sin(14 * t) + 0.5 * t)]
    for i, (label, color, fn) in enumerate(curves):
        pts = [(x0 + (x1 - x0) * k / 100, y1 - (y1 - y0) * fn(k / 100) / 2.6) for k in range(101)]
        d.line(pts, fill=color, width=5)
        d.rectangle([x1 - 330, y0 + 10 + i * 40, x1 - 300, y0 + 30 + i * 40], fill=color)
        d.text((x1 - 290, y0 + 5 + i * 40), label, fill="black", font=fs)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def scanned_page() -> bytes:
    img = Image.new("L", (1400, 790), 246)
    d = ImageDraw.Draw(img)
    big, f = _font(48), _font(32)
    d.text((80, 50), "Learning-Rate Schedules", fill=20, font=big)
    lines = ["Step decay: multiply the learning rate by 0.1 every 30 epochs.",
             "Cosine annealing: eta_t = eta_min + 1/2 (eta_max - eta_min)(1 + cos(pi t / T)).",
             "Linear warmup: increase the learning rate from 0 during the first",
             "   few thousand steps; stabilises training of Transformers.",
             "One-cycle policy: warm up, then anneal to a very small value.",
             "Rule of thumb: when the batch size doubles, scale the learning rate."]
    for i, line in enumerate(lines):
        d.text((90, 170 + i * 85), "- " + line, fill=30, font=f)
    img = img.rotate(0.7, fillcolor=246)  # slightly skewed like a real scan
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "PNG")
    return buf.getvalue()


EN = SLIDE + r"""
#align(center + horizon)[
  #text(30pt, weight: "bold", fill: rgb("#1e3a8a"))[Lecture 3: Optimization for Deep Learning]
  #v(0.5em)
  #text(18pt)[Machine Learning · Winter Term]
]
#pagebreak()
= Gradient Descent
- Goal: minimise the empirical risk $L(theta) = 1/n sum_(i=1)^n ell(f_theta (x_i), y_i)$.
- Update rule with learning rate $eta > 0$:
  $ theta_(t+1) = theta_t - eta nabla_theta L(theta_t) $
- The negative gradient is the direction of steepest descent.
- Full-batch gradient descent needs one pass over all $n$ examples per step.
#pagebreak()
= Choosing the Learning Rate
#table(columns: (auto, 1fr), inset: 8pt, stroke: 0.6pt,
  [*Learning rate*], [*Typical behaviour*],
  [too small (e.g. $10^(-5)$)], [very slow progress, may stall on plateaus],
  [well chosen (e.g. $10^(-2)$)], [fast and stable decrease of the loss],
  [too large (e.g. $1$)], [oscillation or divergence; loss explodes],
)
For a convex $L$ with $beta$-Lipschitz gradient, gradient descent converges for $eta <= 1/beta$.
#pagebreak()
= Effect of the Learning Rate
#align(center)[#image("loss.png", height: 8.6cm)]
#align(center)[#text(13pt)[Figure 3.1: Training loss over epochs for three learning rates.]]
#pagebreak()
= Stochastic Gradient Descent and Momentum
- SGD uses a random mini-batch $B$: $g_t = 1/abs(B) sum_(i in B) nabla ell_i (theta_t)$ — cheap, noisy, unbiased.
- Momentum keeps a velocity $v_(t+1) = mu v_t - eta g_t$, then $theta_(t+1) = theta_t + v_(t+1)$, with $mu approx 0.9$.
- Momentum damps oscillations in steep directions and accelerates along consistent directions.
#pagebreak()
= Adam
- Keeps exponential moving averages of the gradient $m_t$ and of its square $v_t$ ($beta_1 = 0.9$, $beta_2 = 0.999$).
- Bias correction: $hat(m)_t = m_t / (1 - beta_1^t)$, $hat(v)_t = v_t / (1 - beta_2^t)$.
- Update: $theta_(t+1) = theta_t - eta hat(m)_t / (sqrt(hat(v)_t) + epsilon)$ — a per-parameter adaptive step size.
#pagebreak()
#image("scan.png", width: 100%)
"""

DE = SLIDE + r"""
#align(center + horizon)[
  #text(30pt, weight: "bold", fill: rgb("#1e3a8a"))[Vorlesung 4: Regularisierung]
  #v(0.5em)
  #text(18pt)[Maschinelles Lernen · Wintersemester]
]
#pagebreak()
= Überanpassung
- Ein Modell ist überangepasst, wenn der Trainingsfehler klein, der Testfehler aber groß ist.
- Ursachen: zu viele Parameter im Verhältnis zur Datenmenge, zu lange Trainingsdauer, verrauschte Daten.
- Erkennung: Trainings- und Validierungsfehler gemeinsam beobachten.
#pagebreak()
= L2-Regularisierung (Weight Decay)
- Regularisierte Verlustfunktion: $tilde(L)(theta) = L(theta) + lambda/2 norm(theta)_2^2$.
- Gradientenschritt: $theta_(t+1) = (1 - eta lambda) theta_t - eta nabla L(theta_t)$ — die Gewichte schrumpfen in jedem Schritt.
- Großes $lambda$: einfacheres Modell, Gefahr der Unteranpassung.
#pagebreak()
= Dropout
- Während des Trainings wird jedes Neuron mit Wahrscheinlichkeit $p$ (typisch $0.5$) deaktiviert.
- Wirkt wie das Training eines Ensembles vieler Teilnetze mit geteilten Gewichten.
- Zur Testzeit werden alle Neuronen verwendet und die Aktivierungen mit $1 - p$ skaliert.
#pagebreak()
= Weitere Verfahren
#table(columns: (auto, 1fr), inset: 8pt, stroke: 0.6pt,
  [*Verfahren*], [*Idee*],
  [Early Stopping], [Training beenden, sobald der Validierungsfehler wieder steigt],
  [Datenaugmentation], [Trainingsdaten durch Transformationen (Drehen, Spiegeln, Rauschen) vergrößern],
  [Batch-Normalisierung], [Normalisiert Aktivierungen je Mini-Batch; wirkt leicht regularisierend],
)
"""


def build(out_dir: Path) -> None:
    import typst

    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "loss.png").write_bytes(loss_chart())
        (root / "scan.png").write_bytes(scanned_page())
        for name, src in (("lecture03_optimization_en.pdf", EN), ("vorlesung04_regularisierung_de.pdf", DE)):
            (root / "doc.typ").write_text(src, encoding="utf-8")
            (out_dir / name).write_bytes(typst.compile(str(root / "doc.typ"), root=str(root)))
            print("wrote", out_dir / name)


if __name__ == "__main__":
    build(Path(sys.argv[1] if len(sys.argv) > 1 else "samples"))

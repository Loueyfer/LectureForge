"""Generates small lecture PDFs for tests with Typst (no binary fixtures in the repo)."""

from __future__ import annotations

import io
import tempfile
from pathlib import Path

EN_PAGES = [
    ("Gradient Descent", "Gradient descent is an iterative optimization algorithm that minimizes a loss function by "
     "moving the parameters in the direction of the negative gradient. The learning rate controls the step size of "
     "each update: a learning rate that is too large makes the iterates diverge, while a very small learning rate "
     "makes convergence slow. The update rule is $theta_(t+1) = theta_t - eta nabla L(theta_t)$."),
    ("Stochastic Gradient Descent", "Stochastic gradient descent (SGD) estimates the gradient from a random "
     "mini-batch of training examples instead of the full data set. This makes each step cheap and adds noise that "
     "can help escape shallow local minima. Momentum accumulates an exponentially decaying average of past "
     "gradients to accelerate convergence along consistent directions."),
    ("Convergence", "For convex functions with Lipschitz continuous gradients, gradient descent with a sufficiently "
     "small constant learning rate converges to the global minimum. For non-convex neural network losses only "
     "convergence to stationary points can be guaranteed. Learning rate schedules such as step decay or cosine "
     "annealing reduce the learning rate during training."),
]

DE_PAGES = [
    ("Gradientenabstieg", "Der Gradientenabstieg ist ein iteratives Optimierungsverfahren, das eine Verlustfunktion "
     "minimiert, indem die Parameter in Richtung des negativen Gradienten verschoben werden. Die Lernrate bestimmt die "
     "Schrittweite jeder Aktualisierung: Ist die Lernrate zu groß, divergiert das Verfahren; ist sie zu klein, "
     "konvergiert es nur sehr langsam."),
    ("Backpropagation", "Die Fehlerrückführung (Backpropagation) berechnet die Gradienten aller Gewichte eines "
     "neuronalen Netzes effizient mit der Kettenregel. Zuerst wird ein Vorwärtsdurchlauf ausgeführt, danach werden "
     "die Fehlerterme Schicht für Schicht rückwärts propagiert."),
    ("Regularisierung", "Regularisierung verhindert Überanpassung. Bei der L2-Regularisierung wird die Summe der "
     "quadrierten Gewichte zur Verlustfunktion addiert. Dropout schaltet während des Trainings zufällig Neuronen "
     "ab und wirkt dadurch wie ein Ensemble vieler Teilnetze."),
]


def _typst_pdf(body: str, files: dict[str, bytes] | None = None) -> bytes:
    import typst

    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        for name, data in (files or {}).items():
            (root / name).write_bytes(data)
        (root / "doc.typ").write_text('#set page(paper: "a4")\n#set text(size: 12pt)\n' + body, encoding="utf-8")
        return typst.compile(str(root / "doc.typ"), root=str(root))


def lecture_pdf(pages: list[tuple[str, str]]) -> bytes:
    parts = []
    for i, (title, text) in enumerate(pages):
        if i:
            parts.append("#pagebreak()")
        parts.append(f"= {title}\n\n{text}\n")
    return _typst_pdf("\n".join(parts))


def scanned_pdf() -> bytes:
    """Page 1: normal text. Page 2: only an image of text (a 'scanned' page) -> must go to the vision model."""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (1200, 800), "white")
    draw = ImageDraw.Draw(img)
    for i, line in enumerate(["Momentum Methods", "Nesterov accelerated gradient", "looks ahead before stepping"]):
        draw.text((80, 120 + i * 90), line, fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    body = (f"= Optimizers\n\n{EN_PAGES[1][1]}\n\n#pagebreak()\n"
            '#image("scan.png", width: 100%)\n')
    return _typst_pdf(body, {"scan.png": buf.getvalue()})


def english_pdf() -> bytes:
    return lecture_pdf(EN_PAGES)


def german_pdf() -> bytes:
    return lecture_pdf(DE_PAGES)

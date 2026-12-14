// LectureForge export template. Data comes from a JSON file passed via sys.inputs.data.
// Markdown + LaTeX math are rendered with cmarker + mitex (vendored; no network needed).
#import "@preview/cmarker:0.1.10"
#import "@preview/mitex:0.2.8": mitex

#let data = json(sys.inputs.at("data", default: "data.json"))
#let L = data.labels
#let accent = rgb(data.at("accent", default: "#1e4fa3"))
#let is-key = data.variant == "key"

#let md(s) = {
  if s == none or s == "" { [] } else if data.at("safe_math", default: false) {
    cmarker.render(s, raw-typst: false, h1-level: 4, set-document-title: false)
  } else {
    cmarker.render(s, math: mitex, raw-typst: false, h1-level: 4, set-document-title: false)
  }
}

#set document(title: data.title)
#set text(
  font: ("Libertinus Serif", "Noto Serif", "Noto Serif CJK SC", "Noto Sans CJK SC", "Noto Naskh Arabic", "Noto Sans Devanagari", "DejaVu Sans"),
  size: 10.5pt,
  lang: data.lang,
)
#set par(justify: true, leading: 0.62em, spacing: 0.9em)
#set list(indent: 0.6em)
#set enum(indent: 0.6em)
#show heading: set text(fill: accent)
#show heading: set block(above: 1.1em, below: 0.6em)
#show raw.where(block: true): it => block(fill: luma(245), inset: 7pt, radius: 3pt, width: 100%, it)

#set page(
  paper: data.at("paper", default: "a4"),
  margin: (x: 2.1cm, top: 2.3cm, bottom: 2.1cm),
  header: context {
    if counter(page).get().first() > 1 {
      set text(8.5pt, fill: luma(110))
      [#data.course.title #h(1fr) #data.title]
      v(-4pt)
      line(length: 100%, stroke: 0.4pt + luma(200))
    }
  },
  footer: context {
    set text(8.5pt, fill: luma(110))
    if is-key [#text(fill: rgb("#b42318"), weight: "bold")[#L.answer_key]] else [#data.at("footer", default: "")]
    h(1fr)
    counter(page).display("1 / 1", both: true)
  },
)

// ------------------------------------------------------------------------------------------ title block
#let title-block(version) = {
  block(width: 100%, inset: (bottom: 10pt), stroke: (bottom: 1.4pt + accent))[
    #set par(justify: false)
    #grid(columns: (1fr, auto),
      text(9pt, fill: luma(90))[#data.course.code #if data.course.code != "" and data.course.term != "" [·] #data.course.term],
      text(9pt, fill: luma(90))[#data.at("institution", default: "")],
    )
    #v(4pt)
    #text(18pt, weight: "bold")[#data.title]
    #if version != none and data.version_count > 1 {
      h(8pt)
      box(baseline: 2pt, fill: accent, inset: (x: 7pt, y: 4pt), radius: 3pt,
        text(10pt, fill: white, weight: "bold")[#L.version #version])
    }
    #if is-key {
      h(6pt)
      box(baseline: 2pt, stroke: 1pt + rgb("#b42318"), inset: (x: 7pt, y: 3pt), radius: 3pt,
        text(9.5pt, fill: rgb("#b42318"), weight: "bold")[#L.answer_key])
    }
    #v(2pt)
    #text(11pt)[#data.course.title]
    #if data.at("professor", default: "") != "" [ #h(1fr) #text(9.5pt, fill: luma(80))[#data.professor] ]
  ]
}

#let meta-line() = {
  let parts = ()
  if data.at("total_points", default: 0) > 0 { parts.push([#L.total: *#data.total_points_label*]) }
  if data.at("duration", default: none) != none { parts.push([#L.duration: *#data.duration #L.minutes*]) }
  if data.at("item_count", default: 0) > 0 { parts.push([#L.questions: *#data.item_count*]) }
  if parts.len() > 0 { text(9.5pt)[#parts.join([ #h(6pt)·#h(6pt) ])] }
}

#let student-fields(items) = {
  grid(columns: (1fr, 0.6fr), column-gutter: 14pt,
    [#L.name: #box(width: 1fr, stroke: (bottom: 0.5pt), height: 1.1em)],
    [#L.student_id: #box(width: 1fr, stroke: (bottom: 0.5pt), height: 1.1em)],
  )
  let graded = items.filter(it => it.points > 0)
  if graded.len() > 0 and graded.len() <= 16 {
    v(8pt)
    set text(8.5pt)
    table(
      columns: (auto,) + (1fr,) * graded.len() + (auto,),
      align: center + horizon, inset: 4pt, stroke: 0.5pt + luma(170),
      [#L.question_short], ..graded.map(it => [#it.number]), [*Σ*],
      [#L.points_short], ..graded.map(it => [#it.points_text]), [*#data.total_points_label*],
      [#L.score], ..graded.map(it => []), [],
    )
  }
}

// ------------------------------------------------------------------------------------------ questions
#let check(on) = box(width: 0.85em, height: 0.85em, stroke: 0.7pt + luma(60), radius: 1.5pt, baseline: 1pt,
  if on { align(center + horizon, text(8pt, fill: rgb("#067647"), weight: "bold")[✓]) })

#let options(it) = {
  if it.options.len() > 0 {
    v(2pt)
    pad(left: 1.4em, grid(columns: (auto, auto, 1fr), column-gutter: 6pt, row-gutter: 6pt,
      ..it.options.map(o => (
        check(is-key and o.correct),
        text(weight: if is-key and o.correct { "bold" } else { "regular" })[#o.label)],
        if is-key and o.correct { text(fill: rgb("#067647"))[#md(o.text)] } else { md(o.text) },
      )).flatten()
    ))
  }
}

#let rubric-table(rows) = {
  if rows.len() > 0 {
    v(4pt)
    set text(9pt)
    table(columns: (1fr, auto), inset: 5pt, stroke: 0.5pt + luma(190), fill: (x, y) => if y == 0 { luma(235) },
      [*#L.rubric*], [*#L.points_short*],
      ..rows.map(r => ([*#r.criterion* #if r.description != "" [ — #r.description ]], [#r.points_text])).flatten()
    )
  }
}

#let key-block(it) = {
  block(fill: rgb("#f4f7fc"), stroke: (left: 2.5pt + accent), inset: (x: 10pt, y: 8pt), width: 100%, breakable: true)[
    #set text(10pt)
    #if it.answer != "" [#text(weight: "bold", fill: accent)[#L.answer:] #md(it.answer)]
    #if it.solution != "" [
      #v(3pt)
      #text(weight: "bold", fill: accent)[#L.solution:]
      #md(it.solution)
    ]
    #rubric-table(it.rubric)
    #if it.sources != "" [
      #v(2pt)
      #text(8.5pt, fill: luma(90))[#L.sources: #it.sources]
    ]
  ]
}

#let answer-space(n) = {
  if n > 0 {
    v(4pt)
    for _ in range(n) {
      v(0.95em)
      line(length: 100%, stroke: 0.35pt + luma(205))
    }
  }
}

#let question(it) = {
  block(width: 100%, above: 1.25em, breakable: true)[
    #grid(columns: (1.8em, 1fr, auto), column-gutter: 6pt,
      text(weight: "bold", fill: accent)[#it.number.],
      md(it.question),
      if it.points > 0 { text(9pt, fill: luma(80))[(#it.points_text #L.points_short)] },
    )
    #options(it)
    #if is-key { v(4pt); key-block(it) } else { answer-space(it.lines) }
  ]
}

// ------------------------------------------------------------------------------------------ renderers
#let render-assessment(ver) = {
  title-block(ver.label)
  meta-line()
  v(6pt)
  if not is-key and data.kind == "assessment" { student-fields(ver.items); v(6pt) }
  if data.at("instructions", default: "") != "" and not is-key {
    block(fill: luma(246), inset: 9pt, radius: 3pt, width: 100%)[#text(9.5pt)[*#L.instructions:* #md(data.instructions)]]
  }
  for it in ver.items { question(it) }
}

#let render-flashcards(ver) = {
  title-block(none)
  v(6pt)
  set text(10pt)
  table(columns: (1fr, 1fr), inset: 9pt, stroke: 0.6pt + luma(180),
    fill: (x, y) => if y == 0 { luma(235) },
    [*#L.front*], [*#L.back*],
    ..ver.items.map(it => (
      [#text(8pt, fill: luma(110))[#it.number · #it.topic] \ #md(it.question)],
      [#md(it.answer) #if is-key and it.sources != "" [ \ #text(7.5pt, fill: luma(110))[#it.sources] ]],
    )).flatten()
  )
}

#let render-glossary(ver) = {
  title-block(none)
  v(6pt)
  for it in ver.items {
    block(above: 0.9em, breakable: false)[
      #text(weight: "bold", fill: accent)[#it.question] \
      #md(it.answer)
      #if it.sources != "" [ #text(8pt, fill: luma(110))[(#it.sources)] ]
    ]
  }
}

#let render-sections(ver) = {
  title-block(none)
  v(4pt)
  for it in ver.items {
    heading(level: 2)[#it.topic]
    md(it.question)
    if it.key_terms.len() > 0 {
      v(2pt)
      text(9.5pt)[*#L.key_terms:* #it.key_terms.join(", ")]
    }
    if it.practice.len() > 0 {
      v(4pt)
      text(weight: "bold")[#L.practice]
      for (i, p) in it.practice.enumerate() {
        block(above: 0.6em)[
          #text(weight: "bold")[#(i + 1).] #md(p.question)
          #if is-key [ #block(fill: rgb("#f4f7fc"), inset: 6pt, width: 100%)[#text(9.5pt)[#md(p.answer)]] ]
        ]
      }
    }
    if it.sources != "" { text(8pt, fill: luma(110))[#L.sources: #it.sources] }
  }
}

#for (i, ver) in data.versions.enumerate() {
  if i > 0 { pagebreak() }
  if data.kind == "flashcards" { render-flashcards(ver) }
  else if data.kind == "glossary" { render-glossary(ver) }
  else if data.kind == "sections" { render-sections(ver) }
  else { render-assessment(ver) }
}

"use client";

import { Markdown as MarkdownExt } from "@tiptap/markdown";
import Placeholder from "@tiptap/extension-placeholder";
import { EditorContent, useEditor, useEditorState } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import { Bold, Code, Italic, List, ListOrdered, Sigma, Undo2 } from "lucide-react";
import { useEffect, useRef } from "react";

import { Toggle } from "@/components/ui/toggle";
import { cn } from "@/lib/utils";

/**
 * TipTap rich-text editor that reads and writes Markdown. Math stays as $LaTeX$ text inside the editor
 * (rendered with KaTeX in the preview and typeset by Typst in the PDF).
 */
export function RichEditor({
  value,
  onChange,
  placeholder,
  className,
  minimal = false,
}: {
  value: string;
  onChange: (markdown: string) => void;
  placeholder?: string;
  className?: string;
  minimal?: boolean;
}) {
  const lastEmitted = useRef(value);
  const editor = useEditor({
    immediatelyRender: false,
    extensions: [
      StarterKit.configure({ heading: { levels: [3, 4] } }),
      MarkdownExt,
      Placeholder.configure({ placeholder: placeholder ?? "" }),
    ],
    content: value,
    contentType: "markdown",
    editorProps: {
      attributes: { class: "prose-lf text-sm px-3 py-2 focus:outline-none" },
    },
    onUpdate: ({ editor }) => {
      const md = editor.getMarkdown();
      lastEmitted.current = md;
      onChange(md);
    },
  });

  // external value changes (e.g. after "regenerate") replace the content
  useEffect(() => {
    if (editor && value !== lastEmitted.current) {
      lastEmitted.current = value;
      editor.commands.setContent(value, { contentType: "markdown", emitUpdate: false });
    }
  }, [value, editor]);

  const state = useEditorState({
    editor,
    selector: ({ editor: e }) => ({
      bold: e?.isActive("bold") ?? false,
      italic: e?.isActive("italic") ?? false,
      code: e?.isActive("code") ?? false,
      bullet: e?.isActive("bulletList") ?? false,
      ordered: e?.isActive("orderedList") ?? false,
    }),
  });

  return (
    <div className={cn("rounded-lg border bg-background focus-within:ring-2 focus-within:ring-ring/40", className)}>
      {!minimal && editor && (
        <div className="flex items-center gap-0.5 border-b px-1.5 py-1">
          <Toggle size="sm" pressed={state?.bold} onPressedChange={() => editor.chain().focus().toggleBold().run()} aria-label="Bold">
            <Bold />
          </Toggle>
          <Toggle size="sm" pressed={state?.italic} onPressedChange={() => editor.chain().focus().toggleItalic().run()} aria-label="Italic">
            <Italic />
          </Toggle>
          <Toggle size="sm" pressed={state?.code} onPressedChange={() => editor.chain().focus().toggleCode().run()} aria-label="Code">
            <Code />
          </Toggle>
          <Toggle size="sm" pressed={state?.bullet} onPressedChange={() => editor.chain().focus().toggleBulletList().run()} aria-label="Bullet list">
            <List />
          </Toggle>
          <Toggle size="sm" pressed={state?.ordered} onPressedChange={() => editor.chain().focus().toggleOrderedList().run()} aria-label="Numbered list">
            <ListOrdered />
          </Toggle>
          <Toggle size="sm" pressed={false} onPressedChange={() => editor.chain().focus().insertContent("$x$").run()} aria-label="Insert math">
            <Sigma />
          </Toggle>
          <div className="flex-1" />
          <Toggle size="sm" pressed={false} onPressedChange={() => editor.chain().focus().undo().run()} aria-label="Undo">
            <Undo2 />
          </Toggle>
        </div>
      )}
      <EditorContent editor={editor} />
    </div>
  );
}

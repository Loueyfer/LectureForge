import { GraduationCap } from "lucide-react";

export default function AuthLayout({ children }: LayoutProps<"/">) {
  return (
    <div className="grid min-h-screen lg:grid-cols-[1.1fr_1fr]">
      <div className="relative hidden overflow-hidden bg-sidebar p-12 text-sidebar-foreground lg:flex lg:flex-col">
        <div className="flex items-center gap-2.5">
          <div className="flex size-10 items-center justify-center rounded-lg bg-sidebar-primary text-white">
            <GraduationCap className="size-5" />
          </div>
          <span className="text-lg font-semibold">LectureForge</span>
        </div>
        <div className="mt-auto max-w-md space-y-5">
          <h2 className="text-3xl font-semibold leading-tight tracking-tight text-white">
            Exams, quizzes and study guides — grounded in your own lectures.
          </h2>
          <p className="text-sidebar-foreground/70">
            Upload your slides and scripts. LectureForge plans, writes, solves and validates every item against your
            material, with page-level citations and professionally typeset PDFs.
          </p>
          <ul className="space-y-2 text-sm text-sidebar-foreground/80">
            <li>✓ Hybrid multilingual retrieval (English, Deutsch, …)</li>
            <li>✓ Independent solver &amp; source validation</li>
            <li>✓ Local Qwen models + Gemini, your choice per task</li>
          </ul>
        </div>
        <div className="pointer-events-none absolute -right-24 -top-24 size-96 rounded-full bg-sidebar-primary/20 blur-3xl" />
      </div>
      <div className="flex items-center justify-center p-6">{children}</div>
    </div>
  );
}

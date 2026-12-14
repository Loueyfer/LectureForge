import { Suspense } from "react";

import { AppShell } from "@/components/app-shell";

// The app shell and pages read the URL (usePathname / useParams) and session on the client, so they
// render inside a Suspense boundary: the static shell is prerendered, the rest streams in.
export default function AppLayout({ children }: LayoutProps<"/">) {
  return (
    <Suspense fallback={<div className="min-h-screen bg-background" />}>
      <AppShell>{children}</AppShell>
    </Suspense>
  );
}

import "@fontsource-variable/inter";
import "@fontsource-variable/jetbrains-mono";
import "./globals.css";

import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";

import { AppShell } from "@/components/shell/app-shell";
import { Providers } from "@/components/providers";

export const metadata: Metadata = {
  title: { default: "Namma Transit Pulse", template: "%s · Namma Transit Pulse" },
  description:
    "Real-time lakehouse pipeline and live operations dashboard for Bengaluru's BMTC buses (simulated GPS).",
};

export const viewport: Viewport = {
  themeColor: "#0B0F14",
  width: "device-width",
  initialScale: 1,
};

// Applies the saved theme before first paint, so light-mode users never see a dark flash.
const THEME_SCRIPT = `try{if(localStorage.getItem("ntp-theme")==="light")document.documentElement.classList.add("light")}catch(e){}`;

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" className="h-full" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
      </head>
      <body className="h-full overflow-hidden">
        <Providers>
          <AppShell>{children}</AppShell>
        </Providers>
      </body>
    </html>
  );
}

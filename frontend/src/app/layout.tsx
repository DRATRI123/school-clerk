import type { Metadata, Viewport } from "next";

import { Providers } from "@/components/providers";

import "./globals.css";

export const metadata: Metadata = {
  title: "SCHOOL CLERK PRO · સ્કૂલ ક્લાર્ક પ્રો",
  description: "School administration, service book, pension and document automation",
  manifest: "/manifest.webmanifest",
  icons: { icon: "/icon.svg", apple: "/icon-192.png" },
  appleWebApp: { capable: true, title: "ક્લાર્ક પ્રો", statusBarStyle: "default" },
};

export const viewport: Viewport = { themeColor: "#1f3b73" };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="gu" suppressHydrationWarning>
      <body>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}

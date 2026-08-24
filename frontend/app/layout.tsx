import type { Metadata } from "next";
import { Public_Sans } from "next/font/google";
import "./globals.css";

const publicSans = Public_Sans({
  variable: "--font-public-sans",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "HälsaVeda — Swedish Healthcare, Explained",
  description:
    "Ask anything about Swedish healthcare and get grounded, cited answers from 1177.se, Sweden's official health information service.",
  openGraph: {
    title: "HälsaVeda — Swedish Healthcare, Explained",
    description:
      "Grounded, cited answers about Swedish healthcare — built on 1177.se.",
    url: "https://halsaveda.app",
    siteName: "HälsaVeda",
    locale: "en_US",
    type: "website",
  },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className={`${publicSans.variable} antialiased`}>
        {children}
      </body>
    </html>
  );
}

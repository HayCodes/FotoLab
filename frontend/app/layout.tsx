import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Passport Studio — Professional ID Photos",
  description: "Prepare and print passport photographs in minutes.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}

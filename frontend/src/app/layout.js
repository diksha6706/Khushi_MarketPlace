import { Cormorant_Garamond, Inter } from "next/font/google";
import { AuthProvider } from "@/context/AuthContext";
import "./globals.css";

const cormorant = Cormorant_Garamond({
  subsets: ["latin"],
  weight: ["400", "500", "600", "700"],
  variable: "--font-cormorant",
  display: "swap",
});

const inter = Inter({
  subsets: ["latin"],
  weight: ["300", "400", "500", "600"],
  variable: "--font-inter",
  display: "swap",
});

export const metadata = {
  title: "KHUSHI | Fine Natural & Lab-Grown Diamond Marketplace",
  description:
    "A curated B2C and B2B marketplace for certified natural and lab-grown diamonds.",
};

export default function RootLayout({ children }) {
  return (
    <html lang="en" className={`${cormorant.variable} ${inter.variable}`}>
      <body className="min-h-screen bg-khushi-ivory font-sans text-khushi-charcoal selection:bg-khushi-beige selection:text-khushi-charcoal">
        <AuthProvider>{children}</AuthProvider>
      </body>
    </html>
  );
}

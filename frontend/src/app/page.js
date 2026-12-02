import HomeExperience from "@/components/home/HomeExperience";
import SiteFooter from "@/components/layout/SiteFooter";
import SiteHeader from "@/components/layout/SiteHeader";

export default function HomePage() {
  return (
    <div className="flex min-h-screen flex-col overflow-x-hidden">
      <SiteHeader />
      <main className="flex-1">
        <HomeExperience />
      </main>
      <SiteFooter />
    </div>
  );
}

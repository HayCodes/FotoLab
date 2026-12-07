import { Footer } from "@/components/layout/Footer";
import { Sidebar } from "@/components/layout/Sidebar";
import { Topbar } from "@/components/layout/Topbar";
import { PhotoStudio } from "@/components/studio/PhotoStudio";

// Server component: the static shell renders on the server; only the photo
// workspace ships as client-side JavaScript.
export default function Page() {
  return (
    <div className="app">
      <Sidebar />
      <main className="main">
        <Topbar />
        <div className="content">
          <PhotoStudio
            title={
              <h1>
                Create the perfect ID photo<span className="title-accent">.</span>
              </h1>
            }
          />
          <Footer />
        </div>
      </main>
    </div>
  );
}

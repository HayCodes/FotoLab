import { Crop, Image as ImageIcon, UploadCloud } from "lucide-react";
import { PHOTO_INPUT_ID } from "@/lib/presets";

export function Sidebar() {
  return (
    <aside className="sidebar">
      <div className="brand">
        <div className="brand-logo">
          <Crop size={23} strokeWidth={2.7} />
        </div>
        <div>
          <b>
            passport<span>studio</span>
          </b>
        </div>
      </div>
      <div className="side-heading">WORKSPACE</div>
      <button className="nav active">
        <ImageIcon size={18} /> Photo editor <span className="nav-dot" />
      </button>
      {/* A label opens the file picker without any client-side JavaScript. */}
      <label className="nav" htmlFor={PHOTO_INPUT_ID} style={{ cursor: "pointer" }}>
        <UploadCloud size={18} /> New photo
      </label>
      <div className="side-spacer" />
    </aside>
  );
}

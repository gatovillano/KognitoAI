import { isMvpModuleHidden } from "@/lib/mvp-modules";
import { MvpModuleLanding } from "@/components/MvpModuleLanding";

export default function GalleriesLayout({ children }: { children: React.ReactNode }) {
  if (isMvpModuleHidden("galleries")) {
    return <MvpModuleLanding moduleLabel="Galerías" />;
  }
  return <>{children}</>;
}

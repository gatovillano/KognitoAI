import { isMvpModuleHidden } from "@/lib/mvp-modules";
import { MvpModuleLanding } from "@/components/MvpModuleLanding";

export default function FormsLayout({ children }: { children: React.ReactNode }) {
  if (isMvpModuleHidden("forms")) {
    return <MvpModuleLanding moduleLabel="Formularios" />;
  }
  return <>{children}</>;
}

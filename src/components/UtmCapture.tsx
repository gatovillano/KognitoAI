'use client';

import { useEffect } from "react";
import { captureFirstTouchUtm } from "@/lib/utm";

export function UtmCapture() {
  useEffect(() => {
    captureFirstTouchUtm();
  }, []);

  return null;
}

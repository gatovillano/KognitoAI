export interface UtmAttribution {
  utm_source: string;
  utm_medium: string;
  utm_campaign: string;
  utm_content: string;
  utm_term: string;
  referrer: string;
}

const STORAGE_KEY = "kognito_first_touch_utm";

const EMPTY_ATTRIBUTION: UtmAttribution = {
  utm_source: "",
  utm_medium: "",
  utm_campaign: "",
  utm_content: "",
  utm_term: "",
  referrer: "",
};

export function captureFirstTouchUtm(): UtmAttribution {
  if (typeof window === "undefined") {
    return { ...EMPTY_ATTRIBUTION };
  }

  try {
    const existingRaw = window.sessionStorage.getItem(STORAGE_KEY);
    if (existingRaw) {
      return { ...EMPTY_ATTRIBUTION, ...JSON.parse(existingRaw) };
    }

    const params = new URLSearchParams(window.location.search);
    const data: UtmAttribution = {
      utm_source: params.get("utm_source")?.trim() || "",
      utm_medium: params.get("utm_medium")?.trim() || "",
      utm_campaign: params.get("utm_campaign")?.trim() || "",
      utm_content: params.get("utm_content")?.trim() || "",
      utm_term: params.get("utm_term")?.trim() || "",
      referrer: document.referrer || "",
    };

    window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify(data));
    return data;
  } catch {
    return { ...EMPTY_ATTRIBUTION };
  }
}

export function getStoredUtmAttribution(): UtmAttribution {
  if (typeof window === "undefined") {
    return { ...EMPTY_ATTRIBUTION };
  }

  try {
    const raw = window.sessionStorage.getItem(STORAGE_KEY);
    if (raw) {
      return { ...EMPTY_ATTRIBUTION, ...JSON.parse(raw) };
    }
  } catch {
    // ignore storage errors
  }

  return captureFirstTouchUtm();
}

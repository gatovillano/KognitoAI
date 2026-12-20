// src/lib/timezone.ts

export interface TimeZoneOption {
  value: string;
  label: string;
  region: string;
}

const CURATED_TIMEZONES: Array<{ value: string; city: string; region: string }> = [
  { value: 'UTC', city: 'Tiempo Universal Coordinado (UTC)', region: 'UTC' },
  // América del Sur
  { value: 'America/Argentina/Buenos_Aires', city: 'Buenos Aires', region: 'América' },
  { value: 'America/Argentina/Cordoba', city: 'Córdoba', region: 'América' },
  { value: 'America/Argentina/Mendoza', city: 'Mendoza', region: 'América' },
  { value: 'America/Montevideo', city: 'Montevideo', region: 'América' },
  { value: 'America/Sao_Paulo', city: 'São Paulo', region: 'América' },
  { value: 'America/Santiago', city: 'Santiago', region: 'América' },
  { value: 'America/Asuncion', city: 'Asunción', region: 'América' },
  { value: 'America/La_Paz', city: 'La Paz', region: 'América' },
  { value: 'America/Caracas', city: 'Caracas', region: 'América' },
  { value: 'America/Bogota', city: 'Bogotá', region: 'América' },
  { value: 'America/Lima', city: 'Lima', region: 'América' },
  { value: 'America/Guayaquil', city: 'Guayaquil', region: 'América' },
  // América Central y del Norte
  { value: 'America/Mexico_City', city: 'Ciudad de México', region: 'América' },
  { value: 'America/Monterrey', city: 'Monterrey', region: 'América' },
  { value: 'America/Tijuana', city: 'Tijuana', region: 'América' },
  { value: 'America/Guatemala', city: 'Guatemala', region: 'América' },
  { value: 'America/Costa_Rica', city: 'San José', region: 'América' },
  { value: 'America/Panama', city: 'Panamá', region: 'América' },
  { value: 'America/Havana', city: 'La Habana', region: 'América' },
  { value: 'America/Santo_Domingo', city: 'Santo Domingo', region: 'América' },
  { value: 'America/Puerto_Rico', city: 'San Juan', region: 'América' },
  { value: 'America/New_York', city: 'Nueva York (EST/EDT)', region: 'América' },
  { value: 'America/Chicago', city: 'Chicago (CST/CDT)', region: 'América' },
  { value: 'America/Denver', city: 'Denver (MST/MDT)', region: 'América' },
  { value: 'America/Los_Angeles', city: 'Los Ángeles (PST/PDT)', region: 'América' },
  { value: 'America/Toronto', city: 'Toronto', region: 'América' },
  { value: 'America/Vancouver', city: 'Vancouver', region: 'América' },
  // Europa
  { value: 'Europe/London', city: 'Londres', region: 'Europa' },
  { value: 'Europe/Lisbon', city: 'Lisboa', region: 'Europa' },
  { value: 'Atlantic/Canary', city: 'Islas Canarias', region: 'Europa' },
  { value: 'Europe/Madrid', city: 'Madrid', region: 'Europa' },
  { value: 'Europe/Paris', city: 'París', region: 'Europa' },
  { value: 'Europe/Berlin', city: 'Berlín', region: 'Europa' },
  { value: 'Europe/Rome', city: 'Roma', region: 'Europa' },
  { value: 'Europe/Amsterdam', city: 'Ámsterdam', region: 'Europa' },
  { value: 'Europe/Zurich', city: 'Zúrich', region: 'Europa' },
  { value: 'Europe/Athens', city: 'Atenas', region: 'Europa' },
  { value: 'Europe/Moscow', city: 'Moscú', region: 'Europa' },
  // Asia / Oceanía / África
  { value: 'Africa/Cairo', city: 'El Cairo', region: 'África' },
  { value: 'Africa/Johannesburg', city: 'Johannesburgo', region: 'África' },
  { value: 'Asia/Dubai', city: 'Dubái', region: 'Asia' },
  { value: 'Asia/Kolkata', city: 'Calcuta / Mumbai', region: 'Asia' },
  { value: 'Asia/Bangkok', city: 'Bangkok', region: 'Asia' },
  { value: 'Asia/Singapore', city: 'Singapur', region: 'Asia' },
  { value: 'Asia/Shanghai', city: 'Shanghái / Pekín', region: 'Asia' },
  { value: 'Asia/Tokyo', city: 'Tokio', region: 'Asia' },
  { value: 'Asia/Seoul', city: 'Seúl', region: 'Asia' },
  { value: 'Australia/Sydney', city: 'Sídney', region: 'Oceanía' },
  { value: 'Pacific/Auckland', city: 'Auckland', region: 'Oceanía' },
];

export function isValidTimeZone(tz: string | null | undefined): tz is string {
  if (!tz || typeof tz !== 'string') return false;
  try {
    Intl.DateTimeFormat(undefined, { timeZone: tz });
    return true;
  } catch {
    return false;
  }
}

export function getUserTimeZone(settingsTimezone?: string | null): string {
  if (isValidTimeZone(settingsTimezone)) {
    return settingsTimezone;
  }
  return 'UTC';
}

export function detectBrowserTimeZone(): string {
  try {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    return isValidTimeZone(tz) ? tz : 'UTC';
  } catch {
    return 'UTC';
  }
}

export interface ZonedDateParts {
  year: number;
  month: number; // 1-12
  day: number;
  hour: number;
  minute: number;
  second: number;
}

export function getZonedDateParts(dateInput: Date | string, timeZone: string): ZonedDateParts {
  const date = typeof dateInput === 'string' ? new Date(dateInput) : dateInput;
  const tz = getUserTimeZone(timeZone);
  const formatter = new Intl.DateTimeFormat('en-CA', {
    timeZone: tz,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23',
  });

  const parts = formatter.formatToParts(date);
  const map: Record<string, number> = {};
  for (const part of parts) {
    if (part.type !== 'literal') {
      map[part.type] = parseInt(part.value, 10);
    }
  }

  return {
    year: map.year || date.getUTCFullYear(),
    month: map.month || date.getUTCMonth() + 1,
    day: map.day || date.getUTCDate(),
    hour: (map.hour ?? 0) === 24 ? 0 : (map.hour ?? 0),
    minute: map.minute ?? 0,
    second: map.second ?? 0,
  };
}

/**
 * Converts a real instant (Date or ISO string) into a "wall-clock" Date whose
 * local getters (.getFullYear(), .getMonth(), .getDate(), .getHours(), .getMinutes())
 * reflect the wall-clock time in `timeZone`.
 * Useful for date-fns formatting and calendar grid positioning.
 */
export function toZonedWallDate(dateInput: Date | string, timeZone: string): Date {
  const p = getZonedDateParts(dateInput, timeZone);
  return new Date(p.year, p.month - 1, p.day, p.hour, p.minute, p.second);
}

/**
 * Converts a "wall-clock" Date (whose local getters represent a date/time in `timeZone`)
 * into a UTC ISO-8601 string representing that exact instant in `timeZone`.
 */
export function zonedWallDateToIso(wallDate: Date, timeZone: string): string {
  const tz = getUserTimeZone(timeZone);
  const y = wallDate.getFullYear();
  const m = wallDate.getMonth() + 1;
  const d = wallDate.getDate();
  const hh = wallDate.getHours();
  const mm = wallDate.getMinutes();
  const ss = wallDate.getSeconds();

  const targetAsUtc = Date.UTC(y, m - 1, d, hh, mm, ss);

  const getOffsetMs = (utcMs: number) => {
    const p = getZonedDateParts(new Date(utcMs), tz);
    const zonedAsUtc = Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second);
    return zonedAsUtc - utcMs;
  };

  let offset = getOffsetMs(targetAsUtc);
  let candidateUtc = targetAsUtc - offset;
  // Second pass handles DST boundaries accurately
  offset = getOffsetMs(candidateUtc);
  candidateUtc = targetAsUtc - offset;

  return new Date(candidateUtc).toISOString();
}

export function formatDateInTimeZone(dateInput: Date | string, timeZone: string): string {
  const p = getZonedDateParts(dateInput, timeZone);
  const mm = String(p.month).padStart(2, '0');
  const dd = String(p.day).padStart(2, '0');
  return `${p.year}-${mm}-${dd}`;
}

export function formatTimeInTimeZone(dateInput: Date | string, timeZone: string): string {
  const p = getZonedDateParts(dateInput, timeZone);
  const hh = String(p.hour).padStart(2, '0');
  const mm = String(p.minute).padStart(2, '0');
  return `${hh}:${mm}`;
}

export function getTimeZoneOffsetLabel(timeZone: string, referenceDate: Date = new Date()): string {
  const tz = getUserTimeZone(timeZone);
  const p = getZonedDateParts(referenceDate, tz);
  const zonedAsUtc = Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second);
  const refUtc = Date.UTC(
    referenceDate.getUTCFullYear(),
    referenceDate.getUTCMonth(),
    referenceDate.getUTCDate(),
    referenceDate.getUTCHours(),
    referenceDate.getUTCMinutes(),
    referenceDate.getUTCSeconds()
  );
  const diffMinutes = Math.round((zonedAsUtc - refUtc) / 60000);
  if (diffMinutes === 0) return 'UTC+00:00';
  const sign = diffMinutes > 0 ? '+' : '-';
  const absMins = Math.abs(diffMinutes);
  const hours = String(Math.floor(absMins / 60)).padStart(2, '0');
  const mins = String(absMins % 60).padStart(2, '0');
  return `UTC${sign}${hours}:${mins}`;
}

export function getTimeZoneOptions(extraTimeZones: Array<string | null | undefined> = []): TimeZoneOption[] {
  const now = new Date();
  const seen = new Set<string>();
  const options: TimeZoneOption[] = [];

  for (const item of CURATED_TIMEZONES) {
    if (seen.has(item.value)) continue;
    seen.add(item.value);
    const offset = getTimeZoneOffsetLabel(item.value, now);
    options.push({
      value: item.value,
      label: `(${offset}) ${item.city} — ${item.value}`,
      region: item.region,
    });
  }

  for (const extra of extraTimeZones) {
    if (isValidTimeZone(extra) && !seen.has(extra)) {
      seen.add(extra);
      const offset = getTimeZoneOffsetLabel(extra, now);
      options.push({
        value: extra,
        label: `(${offset}) ${extra}`,
        region: 'Otra',
      });
    }
  }

  return options;
}

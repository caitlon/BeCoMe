/** A person's name for the page; the last name is optional on the API. */
export function fullName(firstName: string, lastName?: string | null): string {
  return `${firstName} ${lastName ?? ""}`.trim();
}

/** The letters shown in place of a missing photo. */
export function initials(firstName: string, lastName?: string | null): string {
  return `${firstName[0]}${lastName?.[0] ?? ""}`.toUpperCase();
}

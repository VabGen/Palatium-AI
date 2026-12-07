/**
 * Session userinfo after ADR 0031 exchange (Big Tech pattern: identity ≠ access token).
 *
 * Display name / avatar / SED directory contacts come from Palatium exchange body
 * (``/me`` + best-effort ``GET api/employee/{id}``). Host ``SedContext.user`` remains
 * the contract surface; exchange fills gaps when host omits FIO.
 */

export type ExchangeUserinfo = {
  readonly id: string;
  readonly orgId: string;
  readonly firstName?: string | null;
  readonly lastName?: string | null;
  readonly middleName?: string | null;
  readonly displayName?: string | null;
  readonly avatarUrl?: string | null;
  readonly phone?: string | null;
  readonly email?: string | null;
  readonly extensionNumber?: string | null;
  readonly officeRoom?: string | null;
  readonly department?: string | null;
  readonly post?: string | null;
  readonly fullPostName?: string | null;
};

export type SessionIdentity = {
  readonly userId: string;
  readonly orgId: string;
  readonly displayName: string | null;
  /** Greeting form when host/exchange gave firstName. */
  readonly firstName: string | null;
  /** Object URL from authenticated avatar fetch; revoke on replace/clear. */
  readonly avatarObjectUrl: string | null;
  /** SED directory phone (EmployeeDto.phone) — Settings fill. */
  readonly phone: string | null;
  /** SED directory email (EmployeeDto.email). */
  readonly email: string | null;
  readonly extensionNumber: string | null;
  readonly officeRoom: string | null;
  readonly department: string | null;
  readonly post: string | null;
  readonly fullPostName: string | null;
};

let identity: SessionIdentity | null = null;
const listeners = new Set<() => void>();

function publish(): void {
  for (const listener of [...listeners]) listener();
}

function optionalTrim(value: unknown): string | null {
  if (typeof value !== 'string') return null;
  const cleaned = value.trim();
  return cleaned.length > 0 ? cleaned : null;
}

export function getSessionIdentity(): SessionIdentity | null {
  return identity;
}

export function subscribeSessionIdentity(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function revokeAvatar(url: string | null): void {
  if (url && url.startsWith('blob:')) {
    URL.revokeObjectURL(url);
  }
}

export function clearSessionIdentity(): void {
  if (identity?.avatarObjectUrl) revokeAvatar(identity.avatarObjectUrl);
  identity = null;
  publish();
}

/**
 * Apply exchange userinfo. Avatar fetch is best-effort: failure → initials fallback.
 */
export async function applyExchangeUserinfo(
  user: ExchangeUserinfo,
  fetchAvatar: (path: string) => Promise<Blob | null>
): Promise<SessionIdentity> {
  const display = optionalTrim(user.displayName);
  const first = optionalTrim(user.firstName);
  const prevAvatar = identity?.avatarObjectUrl ?? null;

  let avatarObjectUrl: string | null = null;
  const avatarPath = typeof user.avatarUrl === 'string' ? user.avatarUrl.trim() : '';
  if (avatarPath) {
    try {
      const blob = await fetchAvatar(avatarPath);
      if (blob && blob.size > 0) {
        avatarObjectUrl = URL.createObjectURL(blob);
      }
    } catch {
      avatarObjectUrl = null;
    }
  }

  identity = {
    userId: user.id,
    orgId: user.orgId,
    displayName: display,
    firstName: first,
    avatarObjectUrl,
    phone: optionalTrim(user.phone),
    email: optionalTrim(user.email),
    extensionNumber: optionalTrim(user.extensionNumber),
    officeRoom: optionalTrim(user.officeRoom),
    department: optionalTrim(user.department),
    post: optionalTrim(user.post),
    fullPostName: optionalTrim(user.fullPostName),
  };
  if (prevAvatar && prevAvatar !== avatarObjectUrl) revokeAvatar(prevAvatar);
  publish();
  return identity;
}

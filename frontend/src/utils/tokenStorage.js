import { TOKEN_STORAGE_KEY } from './constants';

/**
 * Client-side JWT storage helper.
 *
 * Security note (Part 3):
 * Storing a JWT in localStorage allows persisting login across refreshes in
 * a decoupled SPA without cookies/CSRF setup. However, localStorage is
 * readable by JavaScript in the same origin, so XSS mitigation is critical.
 * For hardened production deployments, prefer HttpOnly + Secure + SameSite cookies.
 * Never store passwords or sensitive secrets here.
 */
export function getStoredToken() {
  try {
    return window.localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setStoredToken(token) {
  try {
    if (token) {
      window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
    } else {
      window.localStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    // Ignore storage quota or private-mode errors gracefully.
  }
}

export function clearStoredToken() {
  try {
    window.localStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch {
    // Ignore storage errors gracefully.
  }
}

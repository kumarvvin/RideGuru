// SPDX-License-Identifier: AGPL-3.0-only
// Set only by the protected staging HTML entry point, not local/native demos.
export const STAGING = typeof document !== "undefined" && document.body?.dataset.staging === "true";

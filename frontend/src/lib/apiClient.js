const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000/api/v1";

const DEFAULT_REQUEST_TIMEOUT_MS = 15000;

function extractErrorMessage(payload, fallback) {
  if (!payload) return fallback;
  if (typeof payload.detail === "string") return payload.detail;
  if (Array.isArray(payload.detail) && payload.detail.length > 0) {
    const first = payload.detail[0];
    if (first?.msg) return first.msg;
  }
  return fallback;
}

export async function apiRequest(path, options = {}) {
  const {
    method = "GET",
    body,
    accessToken,
    headers = {},
    timeoutMs = DEFAULT_REQUEST_TIMEOUT_MS,
    signal: externalSignal,
  } = options;

  const isFormData =
    typeof FormData !== "undefined" && body instanceof FormData;

  const requestHeaders = {
    Accept: "application/json",
    ...headers,
  };

  if (body !== undefined && !isFormData) {
    requestHeaders["Content-Type"] = "application/json";
  }
  if (accessToken) {
    requestHeaders.Authorization = `Bearer ${accessToken}`;
  }

  const controller = new AbortController();
  let timedOut = false;
  const onExternalAbort = () => controller.abort();

  if (externalSignal) {
    if (externalSignal.aborted) {
      controller.abort();
    } else {
      externalSignal.addEventListener("abort", onExternalAbort, { once: true });
    }
  }

  const timeoutId =
    timeoutMs > 0
      ? setTimeout(() => {
          timedOut = true;
          controller.abort();
        }, timeoutMs)
      : null;

  let response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      method,
      headers: requestHeaders,
      credentials: "include",
      signal: controller.signal,
      body:
        body === undefined
          ? undefined
          : isFormData
            ? body
            : JSON.stringify(body),
      cache: "no-store",
    });
  } catch (err) {
    if (err?.name === "AbortError") {
      if (timedOut) {
        const timeoutErr = new Error(
          "Request timed out. Please check your connection and try again."
        );
        timeoutErr.isTimeout = true;
        throw timeoutErr;
      }
      throw err;
    }
    throw err;
  } finally {
    if (timeoutId !== null) clearTimeout(timeoutId);
    if (externalSignal) {
      externalSignal.removeEventListener("abort", onExternalAbort);
    }
  }

  if (response.status === 204) {
    return null;
  }

  const payload = await response.json().catch(() => null);
  if (!response.ok) {
    const error = new Error(
      extractErrorMessage(payload, `Request failed with status ${response.status}.`)
    );
    error.status = response.status;
    throw error;
  }

  return payload;
}

export function registerAccount(data) {
  return apiRequest("/auth/register", { method: "POST", body: data });
}

export function loginAccount(data) {
  return apiRequest("/auth/login", { method: "POST", body: data });
}

export function refreshSession() {
  return apiRequest("/auth/refresh", { method: "POST" });
}

export function logoutAccount() {
  return apiRequest("/auth/logout", { method: "POST" });
}

export function fetchCurrentUser(accessToken) {
  return apiRequest("/auth/me", { accessToken });
}

export function listMyBusinesses(accessToken) {
  return apiRequest("/businesses", { accessToken });
}

export function createBusinessAccount(data, accessToken) {
  return apiRequest("/businesses", { method: "POST", body: data, accessToken });
}

export function listBusinessMembers(businessId, accessToken) {
  return apiRequest(`/businesses/${businessId}/members`, { accessToken });
}

export function addBusinessMember(businessId, data, accessToken) {
  return apiRequest(`/businesses/${businessId}/members`, {
    method: "POST",
    body: data,
    accessToken,
  });
}

export function updateBusinessMember(businessId, membershipId, data, accessToken) {
  return apiRequest(`/businesses/${businessId}/members/${membershipId}`, {
    method: "PATCH",
    body: data,
    accessToken,
  });
}

export function removeBusinessMember(businessId, membershipId, accessToken) {
  return apiRequest(`/businesses/${businessId}/members/${membershipId}`, {
    method: "DELETE",
    accessToken,
  });
}

function appendMultiParam(searchParams, key, rawValue) {
  const values = Array.isArray(rawValue)
    ? rawValue
    : rawValue !== undefined && rawValue !== null && rawValue !== ""
      ? [rawValue]
      : [];
  for (const item of values) {
    if (item !== undefined && item !== null && String(item).trim() !== "") {
      searchParams.append(key, String(item).trim());
    }
  }
}

/**
 * Fetch published diamonds from the existing read-only public catalogue API.
 * Supports full multi-value filters, numeric ranges, search, sorting, pagination, and abort signals.
 */
export async function fetchPublicDiamonds(params = {}, options = {}) {
  const searchParams = new URLSearchParams();
  if (params.q && String(params.q).trim()) {
    searchParams.set("q", String(params.q).trim());
  }
  if (params.origin_type) searchParams.set("origin_type", params.origin_type);

  for (const multiKey of [
    "shape",
    "color",
    "clarity",
    "cut",
    "polish",
    "symmetry",
    "fluorescence",
    "lab_name",
  ]) {
    appendMultiParam(searchParams, multiKey, params[multiKey]);
  }

  for (const scalarKey of [
    "min_carat",
    "max_carat",
    "min_price",
    "max_price",
    "sort_by",
  ]) {
    if (
      params[scalarKey] !== undefined &&
      params[scalarKey] !== null &&
      String(params[scalarKey]).trim() !== ""
    ) {
      searchParams.set(scalarKey, String(params[scalarKey]).trim());
    }
  }

  if (params.page) searchParams.set("page", String(params.page));
  if (params.page_size) searchParams.set("page_size", String(params.page_size));

  const query = searchParams.toString();
  const path = query ? `/diamonds?${query}` : "/diamonds";

  const { signal: externalSignal, timeoutMs = DEFAULT_REQUEST_TIMEOUT_MS } = options;
  const controller = new AbortController();
  let timedOut = false;
  const onExternalAbort = () => controller.abort();

  if (externalSignal) {
    if (externalSignal.aborted) {
      controller.abort();
    } else {
      externalSignal.addEventListener("abort", onExternalAbort, { once: true });
    }
  }

  const timeoutId =
    timeoutMs > 0
      ? setTimeout(() => {
          timedOut = true;
          controller.abort();
        }, timeoutMs)
      : null;

  let response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      method: "GET",
      headers: { Accept: "application/json" },
      signal: controller.signal,
      cache: "no-store",
    });
  } catch (err) {
    if (err?.name === "AbortError") {
      if (timedOut) {
        const timeoutErr = new Error(
          "Request timed out. Please check your connection and try again."
        );
        timeoutErr.isTimeout = true;
        throw timeoutErr;
      }
      const abortErr = new Error("Catalogue request cancelled.");
      abortErr.isAbort = true;
      throw abortErr;
    }
    throw err;
  } finally {
    if (timeoutId !== null) clearTimeout(timeoutId);
    if (externalSignal) {
      externalSignal.removeEventListener("abort", onExternalAbort);
    }
  }

  const payload = await response.json().catch(() => null);
  if (!response.ok || !payload) {
    const error = new Error(
      extractErrorMessage(payload, "Unable to load published diamond catalogue.")
    );
    error.status = response.status;
    throw error;
  }

  return payload;
}

/**
 * Fetch public detail for a single published, available diamond from an approved supplier.
 */
export async function fetchPublicDiamondDetail(diamondId) {
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), DEFAULT_REQUEST_TIMEOUT_MS);
  try {
    const response = await fetch(
      `${API_BASE_URL}/diamonds/${encodeURIComponent(diamondId)}`,
      {
        method: "GET",
        headers: { Accept: "application/json" },
        signal: controller.signal,
        cache: "no-store",
      }
    );
    const payload = await response.json().catch(() => null);
    if (!response.ok || !payload) {
      const error = new Error(
        extractErrorMessage(payload, "Diamond listing not found or unavailable.")
      );
      error.status = response.status;
      throw error;
    }
    return payload;
  } catch (err) {
    if (err?.name === "AbortError") {
      const timeoutErr = new Error(
        "Request timed out while loading diamond details."
      );
      timeoutErr.isTimeout = true;
      throw timeoutErr;
    }
    throw err;
  } finally {
    clearTimeout(timeoutId);
  }
}

export async function fetchPublicDiamondMediaUrl(diamondId, mediaId) {
  return apiRequest(
    `/diamonds/${encodeURIComponent(diamondId)}/media/${encodeURIComponent(mediaId)}/url`
  );
}

export async function fetchPublicDiamondCertUrl(diamondId, certId) {
  return apiRequest(
    `/diamonds/${encodeURIComponent(diamondId)}/certifications/${encodeURIComponent(certId)}/url`
  );
}

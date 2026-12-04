"use server";

import { notFound, redirect } from "next/navigation";
import { FETCH_LISTINGS_LIMIT } from "@/constants/listings";
import { OFFERS_PAGE_SIZE } from "@/constants/offers";
import { clearAuthCookies, getTokensFromCookies } from "@/lib/auth";
import { API_BASE_URL } from "@/lib/constants";
import { APIError, ErrorMessages } from "@/lib/errors";
import {
  CreateItemPayload,
  CreateSubletPayload,
  Item,
  Listing,
  Offer,
  ListingImage,
  PaginatedResponse,
  Question,
  Sublet,
  UpdateListingPayload,
  User,
} from "@/lib/types";

function formatFieldName(key: string): string {
  return key.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

// recursively find the first leaf error string from a nested error object.
// handles: { title: ["Required"] }, { additional_data: { condition: "Required" } }, etc.
function parseFirstFieldError(obj: Record<string, unknown>): string {
  for (const key of Object.keys(obj)) {
    const value = obj[key];

    if (typeof value === "string") {
      return `${formatFieldName(key)}: ${value}`;
    }

    if (Array.isArray(value) && typeof value[0] === "string") {
      return `${formatFieldName(key)}: ${value[0]}`;
    }

    if (typeof value === "object" && value !== null) {
      return parseFirstFieldError(value as Record<string, unknown>);
    }
  }

  return `${ErrorMessages.API_REQUEST_FAILED}`;
}

async function safeFetch(url: string, init: RequestInit): Promise<Response> {
  try {
    return await fetch(url, init);
  } catch {
    throw new Error("Unable to reach the server. Please check your connection and try again.");
  }
}

// base fetch function for server actions
async function serverFetch<T>(endpoint: string, options: RequestInit = {}): Promise<T> {
  const url = `${API_BASE_URL}${endpoint}`;

  const tokens = await getTokensFromCookies();
  const accessToken = tokens?.accessToken;

  if (!accessToken) {
    await clearAuthCookies();
    redirect("/");
  }

  const headers: Record<string, string> = {
    Authorization: `Bearer ${accessToken}`,
    ...(options.headers as Record<string, string>),
  };

  // FormData must set its own Content-Type so the multipart boundary is included
  if (options.body && !(options.body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
  }

  const response = await safeFetch(url, { ...options, headers });

  if (!response.ok) {
    if (response.status === 401) {
      await clearAuthCookies();
      redirect("/");
    }

    // 5xx: server error - don't bother parsing body, sanitize in prod
    if (response.status >= 500) {
      const message =
        process.env.NODE_ENV === "production"
          ? "Something went wrong. Please try again."
          : `Server error: ${response.status}`;
      throw new APIError(message, response.status);
    }

    // 4xx: client error - parse field-level errors from response body
    const errorData = await response.json().catch(() => null);
    const errorMessage = errorData
      ? parseFirstFieldError(errorData)
      : `${ErrorMessages.API_REQUEST_FAILED}: ${response.status}`;

    throw new APIError(errorMessage, response.status);
  }

  // 204 No Content (e.g. DELETE) has no body to parse
  if (response.status === 204) return undefined as T;

  return response.json();
}

// ------------------------------------------------------------
// user
// ------------------------------------------------------------
export async function getCurrentUser(): Promise<User> {
  return await serverFetch<User>("/market/user/me/");
}

// ------------------------------------------------------------
// items
// ------------------------------------------------------------
export async function getItems({
  pageParam = 1,
  search = "",
  category,
  condition,
  minPrice,
  maxPrice,
}: {
  pageParam?: unknown;
  search?: string;
  category?: string;
  condition?: string;
  minPrice?: string;
  maxPrice?: string;
}) {
  const page = typeof pageParam === "number" ? pageParam : 1;
  const offset = (page - 1) * FETCH_LISTINGS_LIMIT;

  const params = new URLSearchParams();
  params.append("type", "item");
  params.append("limit", FETCH_LISTINGS_LIMIT.toString());
  params.append("offset", offset.toString());

  if (search.trim()) params.append("title", search.trim());
  if (category) params.append("category", category);
  if (condition) params.append("condition", condition);
  if (minPrice !== undefined) params.append("min_price", minPrice.toString());
  if (maxPrice !== undefined) params.append("max_price", maxPrice.toString());

  return await serverFetch<PaginatedResponse<Item>>(`/market/listings/?${params.toString()}`);
}

// ------------------------------------------------------------
// sublets
// ------------------------------------------------------------
export async function getSublets({
  pageParam = 1,
  numBeds,
  numBaths,
  startDate,
  endDate,
  minPrice,
  maxPrice,
}: {
  pageParam?: unknown;
  numBeds?: string;
  numBaths?: string;
  startDate?: string;
  endDate?: string;
  minPrice?: string;
  maxPrice?: string;
}) {
  const page = typeof pageParam === "number" ? pageParam : 1;
  const offset = (page - 1) * FETCH_LISTINGS_LIMIT;

  const params = new URLSearchParams();
  params.append("type", "sublet");
  params.append("limit", FETCH_LISTINGS_LIMIT.toString());
  params.append("offset", offset.toString());

  if (numBeds !== undefined) params.append("beds", numBeds.toString());
  if (numBaths !== undefined) params.append("baths", numBaths.toString());
  if (startDate) params.append("start_date", startDate);
  if (endDate) params.append("end_date", endDate);
  if (minPrice !== undefined) params.append("min_price", minPrice.toString());
  if (maxPrice !== undefined) params.append("max_price", maxPrice.toString());

  return await serverFetch<PaginatedResponse<Sublet>>(`/market/listings/?${params.toString()}`);
}

// ------------------------------------------------------------
// single listing (items or sublets)
// ------------------------------------------------------------
export async function getListing(id: string) {
  return await serverFetch<Item | Sublet>(`/market/listings/${id}/`);
}

export async function getListingOrNotFound(id: string) {
  try {
    return await getListing(id);
  } catch (error) {
    if (error instanceof APIError && error.status === 404) notFound();
    throw error;
  }
}

// ------------------------------------------------------------
// questions
// ------------------------------------------------------------
export async function getQuestions(listingId: number) {
  return await serverFetch<Question[]>(`/market/listings/${listingId}/questions/`);
}

export async function askQuestion(listingId: number, question: string) {
  return await serverFetch<Question>(`/market/listings/${listingId}/questions/`, {
    method: "POST",
    body: JSON.stringify({ question }),
  });
}

export async function updateQuestion(
  questionId: number,
  payload: Partial<Pick<Question, "answer" | "is_public">>
) {
  return await serverFetch<Question>(`/market/questions/${questionId}/`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function setQuestionHelpful(questionId: number, helpful: boolean) {
  return await serverFetch<Question>(`/market/questions/${questionId}/helpful/`, {
    method: helpful ? "POST" : "DELETE",
  });
}

// ------------------------------------------------------------
// offers
// ------------------------------------------------------------
export async function createOffer({
  listingId,
  offeredPrice,
  message,
}: {
  listingId: number;
  offeredPrice: number;
  message?: string;
}): Promise<Offer> {
  return await serverFetch<Offer>(`/market/listings/${listingId}/offers/`, {
    method: "POST",
    body: JSON.stringify({
      offered_price: offeredPrice,
      message,
    }),
  });
}

export async function getOffersReceivedForListing(listingId: number, page = 1) {
  const params = new URLSearchParams({
    limit: String(OFFERS_PAGE_SIZE),
    offset: String((page - 1) * OFFERS_PAGE_SIZE),
  });
  return await serverFetch<PaginatedResponse<Offer>>(
    `/market/listings/${listingId}/offers/?${params}`
  );
}

export async function changeOfferStatus(offerId: number, status: Offer["status"]) {
  return await serverFetch<Offer>(`/market/offers/${offerId}/status/`, {
    method: "PATCH",
    body: JSON.stringify({ status }),
  });
}

// ------------------------------------------------------------
// offers: current user's offer for a listing
// ------------------------------------------------------------
export async function getMyOfferForListing(listingId: number): Promise<Offer | null> {
  try {
    return await serverFetch<Offer>(`/market/listings/${listingId}/offers/mine/`);
  } catch (error) {
    // the endpoint 404s when the user hasn't made an offer, which isn't an error here
    if (error instanceof APIError && error.status === 404) return null;
    throw error;
  }
}

export async function updateMyOfferDetails(
  offerId: number,
  payload: { offeredPrice: number; message?: string }
): Promise<Offer> {
  return await serverFetch<Offer>(`/market/offers/${offerId}/details/`, {
    method: "PATCH",
    body: JSON.stringify({
      offered_price: payload.offeredPrice,
      message: payload.message?.trim() || "",
    }),
  });
}

export async function deleteMyOfferForListing(listingId: number): Promise<void> {
  await serverFetch<void>(`/market/listings/${listingId}/offers/`, {
    method: "DELETE",
  });
}

export async function getPhoneStatus() {
  return await serverFetch<{
    phone_number: string | null;
    phone_verified: boolean;
    phone_verified_at: string | null;
  }>("/market/phone/status/");
}

export async function sendVerificationCode(phoneNumber: string) {
  return await serverFetch<{ success: boolean; phone_number: string }>("/market/phone/send-code/", {
    method: "POST",
    body: JSON.stringify({ phone_number: phoneNumber }),
  });
}

export async function verifyPhoneCode(phoneNumber: string, code: string) {
  return await serverFetch<{
    verified: boolean;
    phone_number: string;
  }>("/market/phone/verify-code/", {
    method: "POST",
    body: JSON.stringify({ phone_number: phoneNumber, code }),
  });
}

// ------------------------------------------------------------
// adding and removing listings from favorites
// ------------------------------------------------------------
export async function addToUsersFavorites(listingId: number) {
  return await serverFetch<void>(`/market/listings/${listingId}/favorites/`, {
    method: "POST",
  });
}
export async function deleteFromUsersFavorites(listingId: number) {
  return await serverFetch<void>(`/market/listings/${listingId}/favorites/`, {
    method: "DELETE",
  });
}

export async function getUsersFavorites() {
  return await serverFetch<PaginatedResponse<Item | Sublet>>("/market/favorites/");
}

// ------------------------------------------------------------
// creating new listings
// ------------------------------------------------------------
export type CreateListingPayload = CreateItemPayload | CreateSubletPayload;

export async function createListing(payload: CreateListingPayload): Promise<Listing> {
  return await serverFetch<Listing>("/market/listings/", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateListing(
  listingId: number,
  payload: UpdateListingPayload
): Promise<Listing> {
  return await serverFetch<Listing>(`/market/listings/${listingId}/`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

// images are uploaded after the listing exists, since they attach to a listing id.
// formData field name must be "images" (repeated once per file) to match the backend.
export async function uploadListingImages(
  listingId: number,
  formData: FormData
): Promise<ListingImage[]> {
  return await serverFetch<ListingImage[]>(`/market/listings/${listingId}/images/`, {
    method: "POST",
    body: formData,
  });
}

export async function deleteListingImage(imageId: number): Promise<void> {
  await serverFetch<void>(`/market/listings/images/${imageId}/`, { method: "DELETE" });
}

export async function deleteListing(listingId: number): Promise<void> {
  await serverFetch<void>(`/market/listings/${listingId}/`, { method: "DELETE" });
}

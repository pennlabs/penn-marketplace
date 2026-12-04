"use client";

import { KeyboardEvent, ReactNode, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { questionsQuery } from "@/components/listings/detail/ListingQuestions";
import { cn } from "@/lib/utils";

interface Props {
  listingId: number;
  offersCount: number;
  offers: ReactNode;
  questions: ReactNode;
}

export const SellerTabs = ({ listingId, offersCount, offers, questions }: Props) => {
  const [active, setActive] = useState<"offers" | "questions">("offers");
  const { data } = useQuery(questionsQuery(listingId));

  const tabs = [
    { id: "offers", label: "Offers", count: offersCount, content: offers },
    { id: "questions", label: "Questions", count: data?.length, content: questions },
  ] as const;

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const i = tabs.findIndex((t) => t.id === active);
    const target = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: tabs.length - 1 }[e.key];
    if (target === undefined) return;
    e.preventDefault();
    const next = tabs[(target + tabs.length) % tabs.length].id;
    setActive(next);
    document.getElementById(`tab-${next}`)?.focus();
  };

  return (
    <div className="flex flex-col gap-6">
      <div
        role="tablist"
        aria-label="Offers and questions"
        onKeyDown={onKeyDown}
        className="flex flex-wrap gap-x-6 border-b border-gray-200 sm:gap-x-8"
      >
        {tabs.map(({ id, label, count }) => (
          <button
            key={id}
            type="button"
            role="tab"
            id={`tab-${id}`}
            aria-selected={active === id}
            aria-controls={`panel-${id}`}
            tabIndex={active === id ? 0 : -1}
            onClick={() => setActive(id)}
            className={cn(
              "-mb-px flex cursor-pointer items-center gap-2 border-b-2 pb-3 text-xl font-semibold whitespace-nowrap transition-colors motion-reduce:transition-none sm:text-2xl",
              "rounded-sm focus-visible:ring-2 focus-visible:ring-red-600 focus-visible:outline-none",
              active === id
                ? "border-brand text-gray-900"
                : "border-transparent text-gray-600 hover:text-gray-900"
            )}
          >
            {label}
            {count !== undefined && (
              <span className="rounded-full bg-gray-200 px-2 py-0.5 text-xs font-medium text-gray-700">
                {count}
              </span>
            )}
          </button>
        ))}
      </div>

      {tabs.map(({ id, content }) => (
        <div
          key={id}
          role="tabpanel"
          id={`panel-${id}`}
          aria-labelledby={`tab-${id}`}
          hidden={active !== id}
          // The tab is the section title; keep the panels' own h2 for screen readers only.
          className="[&>*>h2]:sr-only"
        >
          {content}
        </div>
      ))}
    </div>
  );
};

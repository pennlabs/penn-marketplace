"use client";

import { useState } from "react";
import { queryOptions, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Lock } from "lucide-react";
import { toast } from "sonner";
import { askQuestion, getQuestions, setQuestionHelpful, updateQuestion } from "@/lib/actions";
import { queryKeys } from "@/lib/queryKeys";
import type { Question } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Textarea } from "@/components/ui/textarea";

// shared by ListingQuestions and SellerTabs; the page prefetches it, so don't refetch on mount
export const questionsQuery = (listingId: number) =>
  queryOptions({
    queryKey: queryKeys.questions(listingId),
    queryFn: () => getQuestions(listingId),
    staleTime: 30_000,
  });

const SUBMIT_CLASS = "bg-brand hover:bg-brand-hover cursor-pointer text-white";

interface Props {
  listingId: number;
  listingTitle: string;
  ownerLabel: string;
  sellerName: string;
  isOwner: boolean;
}

export const ListingQuestions = ({
  listingId,
  listingTitle,
  ownerLabel,
  sellerName,
  isOwner,
}: Props) => {
  const queryClient = useQueryClient();
  const queryKey = queryKeys.questions(listingId);
  const owner = ownerLabel.toLowerCase();
  const [draft, setDraft] = useState("");

  const { data: questions, isError, refetch } = useQuery(questionsQuery(listingId));

  const ask = useMutation({
    mutationFn: () => askQuestion(listingId, draft.trim()),
    onSuccess: (question) => {
      setDraft("");
      // without a loaded list, prepending would hide everyone else's questions
      if (questions) queryClient.setQueryData<Question[]>(queryKey, [question, ...questions]);
      else queryClient.invalidateQueries({ queryKey });
      toast.success(`Question sent to the ${owner}`);
    },
  });

  return (
    <section className="space-y-6">
      <h2 className="text-2xl font-semibold">
        Questions & Answers
        {!!questions?.length && (
          <span className="ml-2 text-base font-normal text-gray-600">({questions.length})</span>
        )}
      </h2>

      {!questions ? (
        isError ? (
          <div className="flex items-center gap-3">
            <p className="text-sm text-gray-600">Could not load questions.</p>
            <Button variant="outline" size="sm" onClick={() => refetch()}>
              Try again
            </Button>
          </div>
        ) : (
          <p className="text-sm text-gray-600" role="status">
            Loading questions...
          </p>
        )
      ) : questions.length === 0 ? (
        <p className="rounded-lg border border-dashed border-gray-300 p-4 text-sm text-gray-600">
          {isOwner ? "No questions yet." : "No questions yet. Be the first to ask."}
        </p>
      ) : (
        <ul className="space-y-4">
          {questions.map((question) => (
            <QuestionCard
              key={question.id}
              question={question}
              isOwner={isOwner}
              owner={owner}
              sellerName={sellerName}
              listingId={listingId}
            />
          ))}
        </ul>
      )}

      {!isOwner && (
        <form
          className="space-y-3 border-t border-gray-200 pt-6"
          onSubmit={(e) => {
            e.preventDefault();
            ask.mutate();
          }}
        >
          <label htmlFor="new-question" className="block text-base font-semibold">
            Have a question about {listingTitle}?
          </label>
          <Textarea
            id="new-question"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            maxLength={500}
            placeholder={`Ask the ${owner} anything...`}
            className="min-h-24 border-gray-300 bg-white"
          />
          <div className="flex items-center justify-between gap-4">
            <p className="text-sm text-gray-600">
              Only the {owner} sees your question unless they make it public.
            </p>
            <Button
              type="submit"
              disabled={!draft.trim() || ask.isPending}
              className={SUBMIT_CLASS}
            >
              {ask.isPending ? "Sending..." : "Submit"}
            </Button>
          </div>
        </form>
      )}
    </section>
  );
};

interface QuestionCardProps {
  question: Question;
  isOwner: boolean;
  owner: string;
  sellerName: string;
  listingId: number;
}

const QuestionCard = ({ question, isOwner, owner, sellerName, listingId }: QuestionCardProps) => {
  const queryClient = useQueryClient();
  const [answer, setAnswer] = useState(question.answer);
  const [isEditing, setIsEditing] = useState(false);
  const { first_name, last_name } = question.user;
  const askedBy = `${first_name} ${last_name.charAt(0)}`.trim() || "A buyer";

  // merge only the fields a mutation owns, so concurrent mutations don't undo each other
  const mergeQuestion = (fields: Partial<Question>) =>
    queryClient.setQueryData<Question[]>(queryKeys.questions(listingId), (prev) =>
      prev?.map((q) => (q.id === question.id ? { ...q, ...fields } : q))
    );

  const update = useMutation({
    mutationFn: (payload: Partial<Pick<Question, "answer" | "is_public">>) =>
      updateQuestion(question.id, payload),
    onSuccess: ({ answer, answered_at, is_public }, payload) => {
      if (payload.answer === undefined) return mergeQuestion({ is_public });
      setIsEditing(false);
      mergeQuestion({ answer, answered_at });
    },
  });

  const helpful = useMutation({
    mutationFn: () => setQuestionHelpful(question.id, !question.is_helpful),
    onSuccess: ({ helpful_count, is_helpful }) => mergeQuestion({ helpful_count, is_helpful }),
  });

  const showAnswerForm = isOwner && (!question.answer || isEditing);

  return (
    <li className="space-y-2.5 rounded-lg border border-gray-200 bg-white p-4">
      <p className="text-sm break-words text-gray-900">
        <span className="font-semibold text-red-600">Question:</span> {question.question}{" "}
        <span className="text-xs text-gray-600 italic">- {askedBy}</span>
      </p>

      {showAnswerForm ? (
        <form
          className="border-brand/40 space-y-2 border-l-4 pl-3"
          onSubmit={(e) => {
            e.preventDefault();
            update.mutate({ answer: answer.trim() });
          }}
        >
          <Textarea
            aria-label={`Answer to: ${question.question}`}
            value={answer}
            onChange={(e) => setAnswer(e.target.value)}
            maxLength={1000}
            placeholder="Write an answer..."
            className="border-gray-300 bg-white"
          />
          <div className="flex justify-end gap-2">
            {isEditing && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => {
                  setAnswer(question.answer);
                  setIsEditing(false);
                }}
              >
                Cancel
              </Button>
            )}
            <Button
              type="submit"
              size="sm"
              disabled={!answer.trim() || update.isPending}
              className={SUBMIT_CLASS}
            >
              {update.isPending ? "Saving..." : "Answer"}
            </Button>
          </div>
        </form>
      ) : (
        <blockquote className="border-brand space-y-1 rounded-r-md border-l-4 bg-gray-50 py-2 pr-3 pl-3">
          {question.answer ? (
            <>
              <p className="text-sm leading-relaxed whitespace-pre-line text-gray-700">
                {question.answer}
              </p>
              <p className="text-xs text-gray-600 italic">
                - {sellerName}
                {isOwner && (
                  <button
                    type="button"
                    onClick={() => setIsEditing(true)}
                    className="focus-visible:ring-brand ml-2 cursor-pointer rounded-sm font-medium text-red-700 not-italic underline-offset-2 hover:underline focus-visible:ring-2 focus-visible:outline-none"
                  >
                    Edit
                  </button>
                )}
              </p>
            </>
          ) : (
            <p className="text-sm text-gray-600 italic">Waiting for the {owner}&apos;s answer.</p>
          )}
        </blockquote>
      )}

      {question.answer && (!isOwner || question.helpful_count > 0) && (
        <div className="flex items-center gap-2 pt-1">
          {!isOwner && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              aria-pressed={question.is_helpful}
              disabled={helpful.isPending}
              onClick={() => helpful.mutate()}
              className={cn(
                "h-7 cursor-pointer rounded-full px-3 text-xs text-gray-700",
                question.is_helpful &&
                  "border-brand bg-brand/10 hover:bg-brand/15 text-red-700 hover:text-red-700"
              )}
            >
              Helpful
              <span aria-hidden="true">👍</span>
            </Button>
          )}
          {question.helpful_count > 0 && (
            <span className="text-xs text-gray-600">
              {question.helpful_count} {question.helpful_count === 1 ? "person" : "people"} found
              this helpful
            </span>
          )}
        </div>
      )}

      {isOwner ? (
        <label className="flex w-fit cursor-pointer items-center gap-2 text-sm text-gray-700">
          <Checkbox
            checked={question.is_public}
            disabled={update.isPending}
            onCheckedChange={(checked) => update.mutate({ is_public: checked === true })}
          />
          Show this conversation publicly on the listing
        </label>
      ) : (
        !question.is_public && (
          <p className="flex w-fit items-center gap-1.5 rounded-full bg-gray-100 px-2.5 py-1 text-xs font-medium text-gray-700">
            <Lock className="text-brand size-3" aria-hidden="true" />
            Only you and the {owner} can see this
          </p>
        )
      )}
    </li>
  );
};

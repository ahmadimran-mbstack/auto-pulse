"use client";

import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

interface PostPreviewProps {
  imageUrl?: string | null;
  imageLoading?: boolean;
  imageError?: boolean;
  caption: string;
  hashtags?: string[];
  imageAlt?: string;
  aspect?: "square" | "4:5";
}

// Shared component displaying the post image, caption with line breaks, and hashtags
export function PostPreview({
  imageUrl,
  imageLoading = false,
  imageError = false,
  caption,
  hashtags,
  imageAlt = "Post graphic preview",
  aspect = "square",
}: PostPreviewProps) {
  const showImageBox = imageLoading || Boolean(imageUrl) || imageError;

  return (
    <div className="space-y-6 w-full">
      {showImageBox && (
        <div
          className={cn(
            "relative w-full bg-card border border-border rounded-lg overflow-hidden flex items-center justify-center",
            aspect === "4:5" ? "aspect-[4/5]" : "aspect-square"
          )}
        >
          {imageLoading && <Skeleton className="absolute inset-0 size-full" />}
          {imageUrl && !imageLoading && (
            <img src={imageUrl} alt={imageAlt} className="object-cover size-full" />
          )}
          {imageError && !imageLoading && !imageUrl && (
            <span className="text-xs text-muted-foreground">Image failed to load</span>
          )}
        </div>
      )}

      <div className="prose prose-sm max-w-none">
        <p className="text-base leading-relaxed whitespace-pre-wrap">{caption}</p>
      </div>

      {hashtags && hashtags.length > 0 && (
        <div className="flex flex-wrap gap-2 pt-2 border-t border-border/40">
          {hashtags.map((tag, index) => (
            <span key={index} className="text-sm font-medium text-info">
              {tag.startsWith("#") ? tag : `#${tag}`}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}

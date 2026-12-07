"use client";

import * as React from "react";
import { ImageIcon } from "lucide-react";
import { fetchPostImageFileBlob } from "@/lib/api";
import { cn } from "@/lib/utils";

interface PostThumbnailProps {
  postId: string;
  alt: string;
  width?: 240 | 480 | 1200;
  imageUrl?: string | null;
  imageStatus?: string;
  className?: string;
}

// PostThumbnail renders the post's generated image (signed URL or /image/file) or a neutral fallback icon.
export function PostThumbnail({
  postId,
  alt,
  imageUrl,
  imageStatus,
  className,
}: PostThumbnailProps) {
  const hasGeneratedImage =
    Boolean(imageUrl) ||
    imageStatus === "ready" ||
    imageStatus === "fallback_layout";

  const [blobUrl, setBlobUrl] = React.useState<string | null>(null);

  React.useEffect(() => {
    if (imageUrl || !hasGeneratedImage) {
      return;
    }

    let active = true;
    let createdUrl: string | null = null;
    fetchPostImageFileBlob(postId)
      .then((blob) => {
        if (!active) return;
        createdUrl = URL.createObjectURL(blob);
        setBlobUrl(createdUrl);
      })
      .catch(() => {
        if (active) setBlobUrl(null);
      });

    return () => {
      active = false;
      if (createdUrl) {
        URL.revokeObjectURL(createdUrl);
      }
    };
  }, [postId, imageUrl, hasGeneratedImage]);

  const resolvedSrc = imageUrl || blobUrl;

  if (!hasGeneratedImage || !resolvedSrc) {
    return (
      <div
        className={cn(
          "flex items-center justify-center rounded-md border border-border bg-muted text-muted-foreground",
          className
        )}
        aria-label="No image available"
      >
        <ImageIcon className="size-4 opacity-50" strokeWidth={1.5} />
      </div>
    );
  }

  return (
    // eslint-disable-next-line @next/next/no-img-element
    <img
      src={resolvedSrc}
      alt={alt}
      loading="lazy"
      className={cn("rounded-md object-cover border border-border bg-muted", className)}
    />
  );
}

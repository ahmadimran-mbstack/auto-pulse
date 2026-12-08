"use client";

import * as React from "react";
import { Play } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { getDemoVideoUrl } from "@/lib/customization";

export function DemoVideoButton({
  demoId,
  title,
}: {
  demoId: "playground" | "customize";
  title: string;
}) {
  const [open, setOpen] = React.useState(false);
  const [videoUrl, setVideoUrl] = React.useState<string | null>(null);
  const [isLoading, setIsLoading] = React.useState(false);

  const openDemo = async () => {
    setIsLoading(true);
    try {
      setVideoUrl(await getDemoVideoUrl(demoId));
      setOpen(true);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "Could not load demo video.");
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <>
      <Button type="button" variant="outline" size="sm" className="gap-1.5" onClick={openDemo} disabled={isLoading}>
        <Play className="size-4" aria-hidden="true" />
        <span>{isLoading ? "Loading demo…" : "View demo"}</span>
      </Button>
      <Dialog
        open={open}
        onOpenChange={(nextOpen) => {
          setOpen(nextOpen);
          if (!nextOpen) setVideoUrl(null);
        }}
      >
        <DialogContent className="w-full sm:max-w-4xl p-4 sm:p-6">
          <DialogHeader>
            <DialogTitle>{title} demo</DialogTitle>
            <DialogDescription>Watch a quick walkthrough of {title}.</DialogDescription>
          </DialogHeader>
          {videoUrl && (
            <video
              key={videoUrl}
              src={videoUrl}
              controls
              autoPlay
              playsInline
              preload="metadata"
              aria-label={`${title} demo video`}
              className="aspect-video w-full rounded-lg bg-black"
            >
              Your browser does not support WebM video playback.
            </video>
          )}
        </DialogContent>
      </Dialog>
    </>
  );
}

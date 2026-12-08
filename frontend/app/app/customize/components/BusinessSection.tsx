"use client";

import * as React from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { AlertTriangle, PlusIcon, Trash2, Upload } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import {
  deleteBrandLogo,
  deleteProfilePhoto,
  fetchBrandLogoBlobUrl,
  fetchProfilePhotoBlobUrl,
  getBrandDetails,
  updateBrandDetails,
  updateProfilePhotoSettings,
  uploadBrandLogo,
  uploadProfilePhoto,
} from "@/lib/customization";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Switch } from "@/components/ui/switch";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { FileDropzone, type ActiveUploadItem } from "@/components/app/FileDropzone";
import { Section } from "@/components/app/Section";
import { urlAddSchema, type UrlAddValues } from "@/lib/customization-schemas";
import { DocumentRow } from "./DocumentRow";
import type { DocumentSummary } from "@/types/customization";

interface BusinessSectionProps {
  docs: DocumentSummary[];
  businessMention: "never" | "natural" | "often";
  onBusinessMentionChange: (val: "never" | "natural" | "often") => void;
  onAddUrl: (values: UrlAddValues) => Promise<void>;
  onUpload: (files: File[]) => void;
  onToggleEnabled: (doc: DocumentSummary, enabled: boolean) => void;
  onInspect: (doc: DocumentSummary) => void;
  onReprocess: (doc: DocumentSummary) => void;
  onDelete: (doc: DocumentSummary) => void;
  isUploading: boolean;
  activeUploads?: ActiveUploadItem[];
}

export function BusinessSection({
  docs,
  businessMention,
  onBusinessMentionChange,
  onAddUrl,
  onUpload,
  onToggleEnabled,
  onInspect,
  onReprocess,
  onDelete,
  isUploading,
  activeUploads,
}: BusinessSectionProps) {
  const form = useForm<UrlAddValues>({
    resolver: zodResolver(urlAddSchema),
    defaultValues: { url: "", title: "" },
  });

  const urlDocs = docs.filter((d) => d.source_type === "url");
  const fileDocs = docs.filter((d) => d.source_type !== "url");

  const handleUrlSubmit = form.handleSubmit(async (values) => {
    await onAddUrl(values);
    form.reset();
  });

  const brandQuery = useQuery({
    queryKey: ["customization", "brand"],
    queryFn: getBrandDetails,
  });
  const brand = brandQuery.data;

  const [brandName, setBrandName] = React.useState("");
  const [websiteUrl, setWebsiteUrl] = React.useState("");
  const [primaryColor, setPrimaryColor] = React.useState("");
  const [secondaryColor, setSecondaryColor] = React.useState("");
  const [logoPreviewUrl, setLogoPreviewUrl] = React.useState<string | null>(null);
  const logoInputRef = React.useRef<HTMLInputElement | null>(null);
  const [profilePhotoPreviewUrl, setProfilePhotoPreviewUrl] = React.useState<string | null>(null);
  const [profilePhotoVersion, setProfilePhotoVersion] = React.useState(0);
  const profilePhotoInputRef = React.useRef<HTMLInputElement | null>(null);
  const [photoConsent, setPhotoConsent] = React.useState<boolean | null>(null);
  const [usePhotoInPosts, setUsePhotoInPosts] = React.useState<boolean | null>(null);
  const [photoMode, setPhotoMode] = React.useState<"real_cutout" | "character_avatar" | "ai_scene" | null>(null);
  const [characterConsent, setCharacterConsent] = React.useState<boolean | null>(null);
  const [characterStyle, setCharacterStyle] = React.useState<"3d_avatar" | "flat_vector" | "comic" | null>(null);
  const [sceneConsent, setSceneConsent] = React.useState<boolean | null>(null);
  const [sceneStyle, setSceneStyle] = React.useState<"laptop_desk" | "studio" | "stage_talk" | "outdoor" | null>(null);
  const [photoSaveError, setPhotoSaveError] = React.useState<string | null>(null);
  const queryClient = useQueryClient();

  type PhotoSettingsPatch = Parameters<typeof updateProfilePhotoSettings>[0];
  type PhotoSnapshot = {
    photoConsent: boolean | null;
    usePhotoInPosts: boolean | null;
    photoMode: "real_cutout" | "character_avatar" | "ai_scene" | null;
    characterConsent: boolean | null;
    characterStyle: "3d_avatar" | "flat_vector" | "comic" | null;
    sceneConsent: boolean | null;
  };
  const pendingPhotoPatchRef = React.useRef<PhotoSettingsPatch>({});
  const photoSaveTimerRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  const rollbackSnapshotRef = React.useRef<PhotoSnapshot | null>(null);

  const effectiveConsent = photoConsent ?? Boolean(brand?.profile_photo_consent_at);
  const effectiveUseInPosts = usePhotoInPosts ?? Boolean(brand?.use_profile_photo_in_posts);
  const effectivePhotoMode = photoMode ?? (brand?.profile_photo_mode || "ai_scene");
  const effectiveCharacterConsent = characterConsent ?? Boolean(brand?.profile_photo_character_consent_at);
  const effectiveCharacterStyle = characterStyle ?? (brand?.profile_photo_character_style as "3d_avatar" | "flat_vector" | "comic" | null) ?? "3d_avatar";
  const effectiveSceneConsent = sceneConsent ?? Boolean(brand?.profile_photo_scene_consent_at);
  const effectiveSceneStyle = sceneStyle ?? (brand?.profile_photo_scene_style as "laptop_desk" | "studio" | "stage_talk" | "outdoor" | null) ?? "laptop_desk";

  React.useEffect(() => {
    if (!brand) return;
    setBrandName(brand.brand_name || "");
    setWebsiteUrl(brand.website_url || brand.domain || "");
    setPrimaryColor(brand.primary_color || "");
    setSecondaryColor(brand.secondary_color || "");
  }, [brand]);

  React.useEffect(() => {
    let active = true;
    let objUrl: string | null = null;
    if (brand?.has_logo) {
      fetchBrandLogoBlobUrl().then((u) => {
        if (!active) {
          if (u) URL.revokeObjectURL(u);
          return;
        }
        objUrl = u;
        setLogoPreviewUrl(u);
      });
    }
    return () => {
      active = false;
      if (objUrl) URL.revokeObjectURL(objUrl);
    };
  }, [brand?.has_logo, brand?.logo_url]);

  React.useEffect(() => {
    let active = true;
    let objUrl: string | null = null;
    if (brand?.has_profile_photo) {
      fetchProfilePhotoBlobUrl().then((u) => {
        if (!active) {
          if (u) URL.revokeObjectURL(u);
          return;
        }
        objUrl = u;
        setProfilePhotoPreviewUrl(u);
      });
    }
    return () => {
      active = false;
      if (objUrl) URL.revokeObjectURL(objUrl);
    };
  }, [brand?.has_profile_photo, brand?.profile_photo_url, profilePhotoVersion]);

  const saveBrandMutation = useMutation({
    mutationFn: () =>
      updateBrandDetails({
        brand_name: brandName,
        website_url: websiteUrl,
        primary_color: primaryColor,
        secondary_color: secondaryColor,
      }),
    onSuccess: () => {
      toast.success("Brand details saved");
      queryClient.invalidateQueries({ queryKey: ["customization", "brand"] });
    },
    onError: (err: Error) => toast.error(err.message || "Failed to save brand details"),
  });

  const uploadLogoMutation = useMutation({
    mutationFn: (file: File) => uploadBrandLogo(file),
    onSuccess: () => {
      toast.success("Logo uploaded");
      queryClient.invalidateQueries({ queryKey: ["customization", "brand"] });
    },
    onError: (err: Error) => toast.error(err.message || "Failed to upload logo"),
  });

  const deleteLogoMutation = useMutation({
    mutationFn: deleteBrandLogo,
    onSuccess: () => {
      toast.success("Logo removed");
      setLogoPreviewUrl(null);
      queryClient.invalidateQueries({ queryKey: ["customization", "brand"] });
    },
    onError: (err: Error) => toast.error(err.message || "Failed to remove logo"),
  });

  const uploadProfilePhotoMutation = useMutation({
    mutationFn: (file: File) => uploadProfilePhoto(file),
    onSuccess: () => {
      toast.success("Profile picture uploaded");
      setProfilePhotoVersion((v) => v + 1);
      queryClient.invalidateQueries({ queryKey: ["customization", "brand"] });
    },
    onError: (err: Error) => toast.error(err.message || "Failed to upload profile picture"),
  });

  const deleteProfilePhotoMutation = useMutation({
    mutationFn: deleteProfilePhoto,
    onSuccess: () => {
      toast.success("Profile picture removed");
      setProfilePhotoPreviewUrl(null);
      setPhotoConsent(false);
      setUsePhotoInPosts(false);
      queryClient.invalidateQueries({ queryKey: ["customization", "brand"] });
    },
    onError: (err: Error) => toast.error(err.message || "Failed to remove profile picture"),
  });

  const photoSettingsMutation = useMutation({
    mutationFn: updateProfilePhotoSettings,
    onSuccess: (data) => {
      rollbackSnapshotRef.current = null;
      setPhotoSaveError(null);
      setPhotoConsent(Boolean(data.profile_photo_consent_at));
      setUsePhotoInPosts(Boolean(data.use_profile_photo_in_posts));
      setPhotoMode(data.profile_photo_mode || "ai_scene");
      setCharacterConsent(Boolean(data.profile_photo_character_consent_at));
      setSceneConsent(Boolean(data.profile_photo_scene_consent_at));
      if (data.profile_photo_character_style) {
        setCharacterStyle(data.profile_photo_character_style as "3d_avatar" | "flat_vector" | "comic");
      }
      queryClient.setQueryData(["customization", "brand"], data);
    },
    onError: (err: Error) => {
      const snap = rollbackSnapshotRef.current;
      if (snap) {
        setPhotoConsent(snap.photoConsent);
        setUsePhotoInPosts(snap.usePhotoInPosts);
        setPhotoMode(snap.photoMode);
        setCharacterConsent(snap.characterConsent);
        setCharacterStyle(snap.characterStyle);
        setSceneConsent(snap.sceneConsent);
        rollbackSnapshotRef.current = null;
      }
      setPhotoSaveError(err.message || "Failed to save setting. Reverted to previous selection.");
    },
  });

  React.useEffect(() => {
    return () => {
      if (photoSaveTimerRef.current) clearTimeout(photoSaveTimerRef.current);
    };
  }, []);

  const schedulePhotoSettingsSave = React.useCallback(
    (patch: PhotoSettingsPatch) => {
      if (!rollbackSnapshotRef.current) {
        rollbackSnapshotRef.current = {
          photoConsent,
          usePhotoInPosts,
          photoMode,
          characterConsent,
          characterStyle,
          sceneConsent,
        };
      }
      setPhotoSaveError(null);
      pendingPhotoPatchRef.current = { ...pendingPhotoPatchRef.current, ...patch };
      if (photoSaveTimerRef.current) clearTimeout(photoSaveTimerRef.current);
      photoSaveTimerRef.current = setTimeout(() => {
        const batch = pendingPhotoPatchRef.current;
        pendingPhotoPatchRef.current = {};
        photoSaveTimerRef.current = null;
        if (Object.keys(batch).length > 0) {
          photoSettingsMutation.mutate(batch);
        }
      }, 300);
    },
    [photoConsent, usePhotoInPosts, photoMode, characterConsent, characterStyle, sceneConsent, photoSettingsMutation],
  );

  const handleConsentChange = (checked: boolean) => {
    if (!checked) return;
    setPhotoConsent(true);
    schedulePhotoSettingsSave({ consent_confirmed: true });
  };

  const handleUsePhotoToggle = (checked: boolean) => {
    if (checked && effectivePhotoMode === "character_avatar" && (!effectiveConsent || !effectiveCharacterConsent)) {
      toast.error("Confirm both photo and character-generation permissions first.");
      return;
    }
    if (checked && effectivePhotoMode === "ai_scene" && (!effectiveConsent || !effectiveSceneConsent)) {
      toast.error("Confirm both photo and AI scene permissions first.");
      return;
    }
    if (checked && effectivePhotoMode === "real_cutout" && !effectiveConsent) {
      toast.error("Confirm that you own this photo or have permission to use it first.");
      return;
    }
    setUsePhotoInPosts(checked);
    schedulePhotoSettingsSave({ use_in_posts: checked });
  };

  const handleLogoFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (file.size > 2 * 1024 * 1024) {
      toast.error("Logo must be 2 MB or smaller.");
      return;
    }
    const lower = file.name.toLowerCase();
    if (lower.endsWith(".svg") || file.type === "image/svg+xml") {
      toast.error("SVG logos are not allowed. Use PNG, JPG, or WebP.");
      return;
    }
    uploadLogoMutation.mutate(file);
  };

  const handleProfilePhotoFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (file.size > 2 * 1024 * 1024) {
      toast.error("Profile picture must be 2 MB or smaller.");
      return;
    }
    const lower = file.name.toLowerCase();
    if (lower.endsWith(".svg") || file.type === "image/svg+xml") {
      toast.error("SVG profile pictures are not allowed. Use PNG, JPG, or WebP.");
      return;
    }
    uploadProfilePhotoMutation.mutate(file);
  };

  return (
    <div className="space-y-6">
      {brand?.brand_warning && (
        <div className="flex flex-col gap-3 rounded-lg border border-amber-500/30 bg-amber-500/10 p-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-start gap-2.5 text-sm text-foreground">
            <AlertTriangle className="mt-0.5 size-4 shrink-0 text-amber-500" />
            <span>{brand.brand_warning.message}</span>
          </div>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => document.getElementById("brand-details-section")?.scrollIntoView({ behavior: "smooth" })}
          >
            {brand.brand_warning.action_label}
          </Button>
        </div>
      )}

      <Section
        id="brand-details-section"
        title="Brand Details"
        description="Used to style generated post images with your logo, colors, brand name, and clean website domain."
      >
        <div className="space-y-5">
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="brand-name-input">Brand name</Label>
              <Input
                id="brand-name-input"
                placeholder="Your Company"
                value={brandName}
                onChange={(e) => setBrandName(e.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="brand-website-input">
                Website {brand?.domain ? <span className="text-xs text-muted-foreground">({brand.domain})</span> : null}
              </Label>
              <Input
                id="brand-website-input"
                placeholder="yourcompany.com"
                value={websiteUrl}
                onChange={(e) => setWebsiteUrl(e.target.value)}
              />
            </div>
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="brand-primary-color">Primary color (#RRGGBB)</Label>
              <div className="flex items-center gap-2">
                <input
                  type="color"
                  aria-label="Primary color picker"
                  value={/^#[0-9A-Fa-f]{6}$/.test(primaryColor) ? primaryColor : "#2F80FF"}
                  onChange={(e) => setPrimaryColor(e.target.value.toUpperCase())}
                  className="h-9 w-11 cursor-pointer rounded border border-border bg-transparent p-0.5"
                />
                <Input
                  id="brand-primary-color"
                  placeholder="#2F80FF"
                  value={primaryColor}
                  onChange={(e) => setPrimaryColor(e.target.value)}
                />
              </div>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="brand-secondary-color">Secondary color (optional, #RRGGBB)</Label>
              <div className="flex items-center gap-2">
                <input
                  type="color"
                  aria-label="Secondary color picker"
                  value={/^#[0-9A-Fa-f]{6}$/.test(secondaryColor) ? secondaryColor : "#77ACFF"}
                  onChange={(e) => setSecondaryColor(e.target.value.toUpperCase())}
                  className="h-9 w-11 cursor-pointer rounded border border-border bg-transparent p-0.5"
                />
                <Input
                  id="brand-secondary-color"
                  placeholder="Optional tint"
                  value={secondaryColor}
                  onChange={(e) => setSecondaryColor(e.target.value)}
                />
              </div>
            </div>
          </div>

          <div className="space-y-2">
            <Label>Brand logo (PNG, JPG, or WebP, max 2 MB)</Label>
            <input
              ref={logoInputRef}
              type="file"
              accept="image/png,image/jpeg,image/webp"
              className="hidden"
              onChange={handleLogoFileChange}
            />
            <div className="flex flex-wrap items-center gap-4">
              {brand?.has_logo && logoPreviewUrl ? (
                <div className="flex h-16 items-center rounded-md border border-border bg-black/90 px-3">
                  <img src={logoPreviewUrl} alt="Brand logo preview" className="max-h-12 w-auto object-contain" />
                </div>
              ) : (
                <div className="flex h-16 w-32 items-center justify-center rounded-md border border-dashed border-border text-xs text-muted-foreground">
                  No logo
                </div>
              )}
              <div className="flex items-center gap-2">
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={uploadLogoMutation.isPending}
                  onClick={() => logoInputRef.current?.click()}
                >
                  <Upload className="mr-1.5 size-3.5" />
                  {brand?.has_logo ? "Replace logo" : "Upload logo"}
                </Button>
                {brand?.has_logo && (
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    disabled={deleteLogoMutation.isPending}
                    onClick={() => deleteLogoMutation.mutate()}
                  >
                    <Trash2 className="mr-1.5 size-3.5" />
                    Remove
                  </Button>
                )}
              </div>
            </div>
          </div>

          <div className="space-y-2">
            <Label>Profile picture (PNG, JPG, or WebP, max 2 MB)</Label>
            <p className="text-xs text-muted-foreground">
              Your personal headshot, kept separate from the brand logo.
            </p>
            <input
              ref={profilePhotoInputRef}
              type="file"
              accept="image/png,image/jpeg,image/webp"
              className="hidden"
              onChange={handleProfilePhotoFileChange}
            />
            <div className="flex flex-wrap items-center gap-4">
              {brand?.has_profile_photo && profilePhotoPreviewUrl ? (
                <img
                  src={profilePhotoPreviewUrl}
                  alt="Profile picture preview"
                  className="size-16 rounded-full border border-border object-cover"
                />
              ) : (
                <div className="flex size-16 items-center justify-center rounded-full border border-dashed border-border text-xs text-muted-foreground">
                  No photo
                </div>
              )}
              <div className="flex items-center gap-2">
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={uploadProfilePhotoMutation.isPending}
                  onClick={() => profilePhotoInputRef.current?.click()}
                >
                  <Upload className="mr-1.5 size-3.5" />
                  {brand?.has_profile_photo ? "Replace photo" : "Upload photo"}
                </Button>
                {brand?.has_profile_photo && (
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    disabled={deleteProfilePhotoMutation.isPending}
                    onClick={() => deleteProfilePhotoMutation.mutate()}
                  >
                    <Trash2 className="mr-1.5 size-3.5" />
                    Remove
                  </Button>
                )}
              </div>
            </div>

            {brand?.profile_photo_low_resolution && (
              <p className="flex items-center gap-1.5 text-xs text-amber-500">
                <AlertTriangle className="size-3.5 shrink-0" />
                <span>
                  This photo is {brand.profile_photo_short_side_px}px on its short side. For sharp
                  LinkedIn exports, use a photo at least {brand.profile_photo_min_short_side_px}px
                  on the short side.
                </span>
              </p>
            )}

            {brand?.has_profile_photo && (
              <div className="mt-3 divide-y divide-border rounded-lg border border-border bg-card p-4">
                {photoSaveError && (
                  <p className="pb-3 text-xs text-destructive" role="alert">
                    {photoSaveError}
                  </p>
                )}

                {/* 1. Photo ownership & permission checkbox */}
                <div className="pb-4">
                  <label className="flex cursor-pointer items-start gap-2.5">
                    <Checkbox
                      checked={effectiveConsent}
                      disabled={effectiveConsent}
                      onCheckedChange={(value) => handleConsentChange(value === true)}
                      className="mt-0.5 shrink-0"
                    />
                    <span className="text-sm font-medium leading-snug text-foreground">
                      I own this photo or have permission to use it.{" "}
                      <span className="text-xs font-normal text-muted-foreground">
                        Required before your photo can appear on a post. Only the photo you uploaded here is used.
                      </span>
                    </span>
                  </label>
                </div>

                {/* 2. Photo mode segmented control */}
                <div className="space-y-2.5 py-4">
                  <p className="text-sm font-medium text-foreground">Photo mode</p>
                  <div
                    role="radiogroup"
                    aria-label="Photo mode"
                    className="inline-flex flex-wrap gap-1 rounded-md border border-border bg-muted/40 p-1"
                  >
                    {(
                      [
                        { value: "ai_scene", label: "AI scene (default)" },
                        { value: "real_cutout", label: "Real photo cutout" },
                        { value: "character_avatar", label: "AI character from my photo" },
                      ] as const
                    ).map((opt) => {
                      const active = effectivePhotoMode === opt.value;
                      return (
                        <button
                          key={opt.value}
                          type="button"
                          role="radio"
                          aria-checked={active}
                          onClick={() => {
                            setPhotoMode(opt.value);
                            schedulePhotoSettingsSave({ photo_mode: opt.value });
                          }}
                          className={`rounded px-3 py-1.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
                            active
                              ? "bg-background text-foreground shadow-sm"
                              : "text-muted-foreground hover:bg-background/60 hover:text-foreground"
                          }`}
                        >
                          {opt.label}
                        </button>
                      );
                    })}
                  </div>
                </div>

                {/* 3. Mode-specific options (no nested card) */}
                {effectivePhotoMode === "character_avatar" && (
                  <div
                    key="character_avatar"
                    className="space-y-4 py-4 animate-in fade-in duration-150 motion-reduce:animate-none"
                  >
                    <div className="space-y-2">
                      <p className="text-sm font-medium text-foreground">Character style</p>
                      <div
                        role="radiogroup"
                        aria-label="Character style"
                        className="inline-flex flex-wrap gap-1 rounded-md border border-border bg-muted/40 p-1"
                      >
                        {(
                          [
                            { value: "3d_avatar", label: "3D avatar" },
                            { value: "flat_vector", label: "Flat vector" },
                            { value: "comic", label: "Comic / cartoon" },
                          ] as const
                        ).map((opt) => {
                          const active = effectiveCharacterStyle === opt.value;
                          return (
                            <button
                              key={opt.value}
                              type="button"
                              role="radio"
                              aria-checked={active}
                              onClick={() => {
                                setCharacterStyle(opt.value);
                                schedulePhotoSettingsSave({ character_style: opt.value });
                              }}
                              className={`rounded px-3 py-1.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
                                active
                                  ? "bg-background text-foreground shadow-sm"
                                  : "text-muted-foreground hover:bg-background/60 hover:text-foreground"
                              }`}
                            >
                              {opt.label}
                            </button>
                          );
                        })}
                      </div>
                    </div>

                    <label className="flex cursor-pointer items-start gap-2.5">
                      <Checkbox
                        checked={effectiveCharacterConsent}
                        disabled={effectiveCharacterConsent}
                        onCheckedChange={(value) => {
                          if (value === true) {
                            setCharacterConsent(true);
                            schedulePhotoSettingsSave({ character_consent_confirmed: true });
                          }
                        }}
                        className="mt-0.5 shrink-0"
                      />
                      <span>
                        <span className="block text-sm font-medium leading-snug text-foreground">
                          I allow my photo to be sent to the image provider to generate a stylized character.
                        </span>
                        <span className="mt-0.5 block text-xs text-muted-foreground">
                          Only your own uploaded photo is used. You can regenerate or switch back to real-photo mode.
                        </span>
                      </span>
                    </label>
                  </div>
                )}

                {effectivePhotoMode === "ai_scene" && (
                  <div
                    key="ai_scene"
                    className="space-y-4 py-4 animate-in fade-in duration-150 motion-reduce:animate-none"
                  >
                    <div className="space-y-2">
                      <p className="text-sm font-medium text-foreground">Scene style</p>
                      <div
                        role="radiogroup"
                        aria-label="Scene style"
                        className="inline-flex flex-wrap gap-1 rounded-md border border-border bg-muted/40 p-1"
                      >
                        {(
                          [
                            { value: "laptop_desk", label: "Laptop / desk" },
                            { value: "studio", label: "Studio" },
                            { value: "stage_talk", label: "Stage / talk" },
                            { value: "outdoor", label: "Outdoor" },
                          ] as const
                        ).map((opt) => {
                          const active = effectiveSceneStyle === opt.value;
                          return (
                            <button
                              key={opt.value}
                              type="button"
                              role="radio"
                              aria-checked={active}
                              onClick={() => setSceneStyle(opt.value)}
                              className={`rounded px-3 py-1.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
                                active
                                  ? "bg-background text-foreground shadow-sm"
                                  : "text-muted-foreground hover:bg-background/60 hover:text-foreground"
                              }`}
                            >
                              {opt.label}
                            </button>
                          );
                        })}
                      </div>
                    </div>

                    <label className="flex cursor-pointer items-start gap-2.5">
                      <Checkbox
                        checked={effectiveSceneConsent}
                        disabled={effectiveSceneConsent}
                        onCheckedChange={(value) => {
                          if (value === true) {
                            setSceneConsent(true);
                            schedulePhotoSettingsSave({ scene_consent_confirmed: true });
                          }
                        }}
                        className="mt-0.5 shrink-0"
                      />
                      <span>
                        <span className="block text-sm font-medium leading-snug text-foreground">
                          I allow my photo to be sent to the image provider to generate a stylized scene.
                        </span>
                        <span className="mt-0.5 block text-xs text-muted-foreground">
                          Only your own uploaded photo is used. The result is AI-generated and labeled as such.
                        </span>
                      </span>
                    </label>
                  </div>
                )}

                {/* 4. Profile character toggle row */}
                <div className="flex items-center justify-between gap-4 pt-4">
                  <div>
                    <p className="text-sm font-medium text-foreground">
                      Use my profile character when a user is mentioned in the prompt
                    </p>
                    <p className="mt-0.5 text-xs text-muted-foreground">
                      Adds your profile character poster whenever your prompt mentions you, a user, or a character. Otherwise posts use your standard simple card.
                    </p>
                  </div>
                  <Switch
                    checked={effectiveUseInPosts}
                    disabled={
                      (effectivePhotoMode === "real_cutout" && !effectiveConsent) ||
                      (effectivePhotoMode === "character_avatar" && (!effectiveConsent || !effectiveCharacterConsent)) ||
                      (effectivePhotoMode === "ai_scene" && (!effectiveConsent || !effectiveSceneConsent))
                    }
                    onCheckedChange={handleUsePhotoToggle}
                    aria-label="Use profile picture in personal posts"
                  />
                </div>
              </div>
            )}
          </div>

          <div className="flex justify-end">
            <Button
              type="button"
              disabled={saveBrandMutation.isPending}
              onClick={() => saveBrandMutation.mutate()}
            >
              {saveBrandMutation.isPending ? "Saving..." : "Save brand details"}
            </Button>
          </div>
        </div>
      </Section>

      <Section
        title="Business URLs"
        description="Add your website, product pages, or about page. AutoPulse extracts verified facts and terminology."
      >
        <form onSubmit={handleUrlSubmit} className="space-y-3">
          <div className="grid gap-3 sm:grid-cols-[1fr_200px_auto] sm:items-end">
            <div className="space-y-1.5">
              <Label htmlFor="biz-url">Website URL</Label>
              <Input
                id="biz-url"
                placeholder="https://yourcompany.com/about"
                {...form.register("url")}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="biz-url-title">Label (optional)</Label>
              <Input
                id="biz-url-title"
                placeholder="Product page"
                {...form.register("title")}
              />
            </div>
            <Button type="submit" disabled={form.formState.isSubmitting}>
              <PlusIcon className="size-4 mr-1.5" />
              Add URL
            </Button>
          </div>
          {form.formState.errors.url && (
            <p className="text-xs text-status-danger-fg">{form.formState.errors.url.message}</p>
          )}
        </form>

        {urlDocs.length > 0 && (
          <div className="mt-4 space-y-2">
            {urlDocs.map((doc) => (
              <DocumentRow
                key={doc.id}
                doc={doc}
                onToggleEnabled={onToggleEnabled}
                onInspect={onInspect}
                onReprocess={onReprocess}
                onDelete={onDelete}
              />
            ))}
          </div>
        )}
      </Section>

      <Section
        id="business-documents-section"
        title="Business documents"
        description="Upload pitch decks (exported to PDF), one-pagers, case studies, or product docs."
      >
        <div className="space-y-4">
          <FileDropzone
            onFilesSelected={onUpload}
            disabled={isUploading}
            activeUploads={activeUploads}
            label="Drop business documents here or click to upload"
            hint="PDF, DOCX, MD, or TXT · Max 10 MB · Up to 20 documents"
          />

          <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between rounded-lg border border-border bg-card p-4">
            <div>
              <p className="text-sm font-medium text-foreground">Business mention frequency</p>
              <p className="text-xs text-muted-foreground">
                Controls how often the agent references your product or company in posts.
              </p>
            </div>
            <Select value={businessMention} onValueChange={(v) => onBusinessMentionChange(v as "never" | "natural" | "often")}>
              <SelectTrigger className="w-44">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="natural">Natural fit (default)</SelectItem>
                <SelectItem value="often">Mention often</SelectItem>
                <SelectItem value="never">Background only</SelectItem>
              </SelectContent>
            </Select>
          </div>

          {fileDocs.length === 0 ? (
            <p className="text-sm text-muted-foreground py-4 text-center border border-dashed border-border rounded-lg">
              No business documents uploaded yet.
            </p>
          ) : (
            <div className="space-y-2">
              {fileDocs.map((doc) => (
                <DocumentRow
                  key={doc.id}
                  doc={doc}
                  onToggleEnabled={onToggleEnabled}
                  onInspect={onInspect}
                  onReprocess={onReprocess}
                  onDelete={onDelete}
                />
              ))}
            </div>
          )}
        </div>
      </Section>
    </div>
  );
}

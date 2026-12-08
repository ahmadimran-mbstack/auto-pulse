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
  fetchProfileCardPreviewBlobUrl,
  fetchProfileCharacterBlobUrl,
  fetchProfilePhotoBlobUrl,
  fetchProfileSceneBlobUrl,
  generateProfileCharacter,
  generateProfileScene,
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
  const [characterStyle, setCharacterStyle] = React.useState<"3d_avatar" | "flat_vector" | "comic">("3d_avatar");
  const [characterPreviewUrl, setCharacterPreviewUrl] = React.useState<string | null>(null);
  const [characterVersion, setCharacterVersion] = React.useState(0);
  const [sceneConsent, setSceneConsent] = React.useState<boolean | null>(null);
  const [sceneStyle, setSceneStyle] = React.useState<"laptop_desk" | "studio" | "stage_talk" | "outdoor">("laptop_desk");
  const [scenePreviewUrl, setScenePreviewUrl] = React.useState<string | null>(null);
  const [sceneVersion, setSceneVersion] = React.useState(0);
  const [cardPreviewUrl, setCardPreviewUrl] = React.useState<string | null>(null);
  const [isLoadingCardPreview, setIsLoadingCardPreview] = React.useState(false);
  const queryClient = useQueryClient();

  const effectiveConsent = photoConsent ?? Boolean(brand?.profile_photo_consent_at);
  const effectiveUseInPosts = usePhotoInPosts ?? Boolean(brand?.use_profile_photo_in_posts);
  const effectivePhotoMode = photoMode ?? (brand?.profile_photo_mode || "ai_scene");
  const effectiveCharacterConsent = characterConsent ?? Boolean(brand?.profile_photo_character_consent_at);
  const effectiveCharacterStyle = (brand?.profile_photo_character_style as "3d_avatar" | "flat_vector" | "comic" | null) || characterStyle;
  const effectiveSceneConsent = sceneConsent ?? Boolean(brand?.profile_photo_scene_consent_at);
  const effectiveSceneStyle = (brand?.profile_photo_scene_style as "laptop_desk" | "studio" | "stage_talk" | "outdoor" | null) || sceneStyle;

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

  React.useEffect(() => {
    let active = true;
    let objUrl: string | null = null;
    if (brand?.has_profile_character) {
      void fetchProfileCharacterBlobUrl().then((u) => {
        if (!active) {
          if (u) URL.revokeObjectURL(u);
          return;
        }
        objUrl = u;
        setCharacterPreviewUrl(u);
      });
    } else {
      setCharacterPreviewUrl(null);
    }
    return () => {
      active = false;
      if (objUrl) URL.revokeObjectURL(objUrl);
    };
  }, [brand?.has_profile_character, brand?.profile_photo_character_url, characterVersion]);

  const photoSettingsMutation = useMutation({
    mutationFn: updateProfilePhotoSettings,
    onSuccess: (data, variables) => {
      setPhotoConsent(Boolean(data.profile_photo_consent_at));
      setUsePhotoInPosts(Boolean(data.use_profile_photo_in_posts));
      setPhotoMode(data.profile_photo_mode || "real_cutout");
      setCharacterConsent(Boolean(data.profile_photo_character_consent_at));
      setSceneConsent(Boolean(data.profile_photo_scene_consent_at));
      queryClient.invalidateQueries({ queryKey: ["customization", "brand"] });
      if (variables.character_consent_confirmed) {
        toast.success("Character generation permission recorded");
      } else if (variables.scene_consent_confirmed) {
        toast.success("AI scene permission recorded");
      } else if (variables.photo_mode) {
        const label =
          variables.photo_mode === "ai_scene"
            ? "AI editorial scene mode selected"
            : variables.photo_mode === "character_avatar"
              ? "AI character mode selected"
              : "Real photo cutout mode selected";
        toast.success(label);
      } else if (variables.consent_confirmed) {
        toast.success("Photo permission recorded");
      } else if (variables.use_in_posts) {
        toast.success("Profile character enabled when a user is mentioned in your prompt");
      } else if (variables.use_in_posts === false) {
        toast.success("Profile picture disabled for post images");
      }
    },
    onError: (err: Error) => toast.error(err.message || "Failed to update profile picture settings"),
  });

  const generateCharacterMutation = useMutation({
    mutationFn: (style: "3d_avatar" | "flat_vector" | "comic") => generateProfileCharacter(style),
    onSuccess: () => {
      toast.success("Character generated");
      setCharacterVersion((v) => v + 1);
      queryClient.invalidateQueries({ queryKey: ["customization", "brand"] });
    },
    onError: (err: Error) => toast.error(err.message || "Failed to generate character"),
  });

  React.useEffect(() => {
    let active = true;
    let objUrl: string | null = null;
    if (brand?.has_profile_scene) {
      void fetchProfileSceneBlobUrl().then((u) => {
        if (!active) { if (u) URL.revokeObjectURL(u); return; }
        objUrl = u; setScenePreviewUrl(u);
      });
    } else {
      setScenePreviewUrl(null);
    }
    return () => { active = false; if (objUrl) URL.revokeObjectURL(objUrl); };
  }, [brand?.has_profile_scene, brand?.profile_photo_scene_url, sceneVersion]);

  const generateSceneMutation = useMutation({
    mutationFn: (style: "laptop_desk" | "studio" | "stage_talk" | "outdoor") => generateProfileScene(style),
    onSuccess: () => {
      toast.success("AI scene generated");
      setSceneVersion((v) => v + 1);
      queryClient.invalidateQueries({ queryKey: ["customization", "brand"] });
    },
    onError: (err: Error) => toast.error(err.message || "Failed to generate AI scene"),
  });

  const handleConsentChange = (checked: boolean) => {
    if (!checked) return;
    photoSettingsMutation.mutate({ consent_confirmed: true });
  };

  React.useEffect(() => {
    return () => {
      if (cardPreviewUrl) URL.revokeObjectURL(cardPreviewUrl);
    };
  }, [cardPreviewUrl]);

  const handleLoadCardPreview = async () => {
    setIsLoadingCardPreview(true);
    try {
      const nextUrl = await fetchProfileCardPreviewBlobUrl();
      if (!nextUrl) {
        toast.error("Could not render sample poster preview.");
        return;
      }
      setCardPreviewUrl((prev) => {
        if (prev) URL.revokeObjectURL(prev);
        return nextUrl;
      });
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to load sample poster preview");
    } finally {
      setIsLoadingCardPreview(false);
    }
  };

  const handleUsePhotoToggle = (checked: boolean) => {
    if (checked && effectivePhotoMode === "character_avatar" && !effectiveCharacterConsent) {
      toast.error("Confirm character-generation consent first.");
      return;
    }
    if (checked && effectivePhotoMode === "ai_scene" && !effectiveSceneConsent) {
      toast.error("Confirm AI scene consent first.");
      return;
    }
    if (checked && effectivePhotoMode === "real_cutout" && !effectiveConsent) {
      toast.error("Confirm that you own this photo or have permission to use it first.");
      return;
    }
    photoSettingsMutation.mutate({ use_in_posts: checked });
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
              <div className="flex items-start gap-2 rounded-md border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-foreground">
                <AlertTriangle className="mt-0.5 size-3.5 shrink-0 text-amber-500" />
                <span>
                  This photo is {brand.profile_photo_short_side_px}px on its short side. For sharp
                  LinkedIn exports, use a photo at least {brand.profile_photo_min_short_side_px}px
                  on the short side.
                </span>
              </div>
            )}

            {brand?.has_profile_photo && (
              <div className="mt-3 space-y-3 rounded-lg border border-border bg-card p-4">
                <label className="flex items-start gap-2.5 text-sm">
                  <Checkbox
                    checked={effectiveConsent}
                    disabled={effectiveConsent || photoSettingsMutation.isPending}
                    onCheckedChange={(value) => handleConsentChange(value === true)}
                    className="mt-0.5"
                  />
                  <span>
                    <span className="font-medium text-foreground">
                      I own this photo or have permission to use it.
                    </span>
                    <span className="mt-0.5 block text-xs text-muted-foreground">
                      Required before your photo can appear on a post. Only the photo you uploaded
                      here is used.
                    </span>
                  </span>
                </label>
                <div className="flex items-start justify-between gap-4">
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
                    disabled={(effectivePhotoMode === "real_cutout" && !effectiveConsent) || (effectivePhotoMode === "character_avatar" && !effectiveCharacterConsent) || (effectivePhotoMode === "ai_scene" && !effectiveSceneConsent) || photoSettingsMutation.isPending}
                    onCheckedChange={handleUsePhotoToggle}
                    aria-label="Use profile picture in personal posts"
                  />
                </div>

                <div className="space-y-3 border-t border-border pt-3">
                  <p className="text-sm font-medium text-foreground">Photo mode</p>
                  <div className="flex flex-wrap gap-2">
                    <Button type="button" size="sm" variant={effectivePhotoMode === "ai_scene" ? "default" : "outline"} onClick={() => photoSettingsMutation.mutate({ photo_mode: "ai_scene" })}>AI scene (default)</Button>
                    <Button type="button" size="sm" variant={effectivePhotoMode === "real_cutout" ? "default" : "outline"} onClick={() => photoSettingsMutation.mutate({ photo_mode: "real_cutout" })}>Real photo cutout</Button>
                    <Button type="button" size="sm" variant={effectivePhotoMode === "character_avatar" ? "default" : "outline"} onClick={() => photoSettingsMutation.mutate({ photo_mode: "character_avatar" })}>AI character from my photo</Button>
                  </div>

                  {effectivePhotoMode === "ai_scene" && (
                    <div className="space-y-3 rounded-md border border-border/70 p-3">
                      <label className="flex items-start gap-2.5 text-sm">
                        <Checkbox checked={effectiveSceneConsent} disabled={effectiveSceneConsent || photoSettingsMutation.isPending} onCheckedChange={(value) => { if (value === true) photoSettingsMutation.mutate({ scene_consent_confirmed: true }); }} className="mt-0.5" />
                        <span>
                          <span className="font-medium text-foreground">I allow my photo to be sent to the image provider to generate a stylized scene.</span>
                          <span className="mt-0.5 block text-xs text-muted-foreground">Only your own uploaded photo is used. The result is AI-generated and labeled as such.</span>
                        </span>
                      </label>
                      <div className="flex flex-wrap items-center gap-2">
                        <Select value={effectiveSceneStyle} onValueChange={(v) => setSceneStyle(v as "laptop_desk" | "studio" | "stage_talk" | "outdoor")}>
                          <SelectTrigger className="w-52"><SelectValue placeholder="Scene style" /></SelectTrigger>
                          <SelectContent>
                            <SelectItem value="laptop_desk">Laptop / desk</SelectItem>
                            <SelectItem value="studio">Studio</SelectItem>
                            <SelectItem value="stage_talk">Stage / talk</SelectItem>
                            <SelectItem value="outdoor">Outdoor</SelectItem>
                          </SelectContent>
                        </Select>
                        <Button type="button" size="sm" variant="outline" disabled={!effectiveSceneConsent || generateSceneMutation.isPending} onClick={() => generateSceneMutation.mutate(effectiveSceneStyle)}>
                          {generateSceneMutation.isPending ? "Generating..." : brand?.has_profile_scene ? "Regenerate scene" : "Generate scene"}
                        </Button>
                      </div>
                      {brand?.has_profile_scene && scenePreviewUrl ? (
                        <div className="space-y-2">
                          <p className="text-xs text-muted-foreground">AI-generated scene (reused until you regenerate): <span className="font-medium">AI-generated</span></p>
                          <img src={scenePreviewUrl} alt="AI scene preview" className="h-44 w-auto rounded-md border border-border object-cover" />
                        </div>
                      ) : (
                        <p className="text-xs text-muted-foreground">No AI scene generated yet. Generate one to use the editorial hero layout.</p>
                      )}
                    </div>
                  )}

                  {effectivePhotoMode === "character_avatar" && (
                    <div className="space-y-3 rounded-md border border-border/70 p-3">
                      <label className="flex items-start gap-2.5 text-sm">
                        <Checkbox
                          checked={effectiveCharacterConsent}
                          disabled={effectiveCharacterConsent || photoSettingsMutation.isPending}
                          onCheckedChange={(value) => { if (value === true) photoSettingsMutation.mutate({ character_consent_confirmed: true }); }}
                          className="mt-0.5"
                        />
                        <span>
                          <span className="font-medium text-foreground">I allow my photo to be sent to the image provider to generate a stylized character.</span>
                          <span className="mt-0.5 block text-xs text-muted-foreground">Only your own uploaded photo is used. You can regenerate or switch back to real-photo mode.</span>
                        </span>
                      </label>

                      <div className="flex flex-wrap items-center gap-2">
                        <Select value={effectiveCharacterStyle} onValueChange={(v) => { const s = v as "3d_avatar" | "flat_vector" | "comic"; setCharacterStyle(s); photoSettingsMutation.mutate({ character_style: s }); }}>
                          <SelectTrigger className="w-52"><SelectValue placeholder="Style" /></SelectTrigger>
                          <SelectContent>
                            <SelectItem value="3d_avatar">3D avatar</SelectItem>
                            <SelectItem value="flat_vector">Flat vector illustration</SelectItem>
                            <SelectItem value="comic">Comic/cartoon</SelectItem>
                          </SelectContent>
                        </Select>
                        <Button type="button" size="sm" variant="outline" disabled={!effectiveCharacterConsent || generateCharacterMutation.isPending} onClick={() => generateCharacterMutation.mutate(effectiveCharacterStyle)}>
                          {generateCharacterMutation.isPending ? "Generating..." : brand?.has_profile_character ? "Regenerate character" : "Generate character"}
                        </Button>
                      </div>

                      {brand?.has_profile_character && characterPreviewUrl ? (
                        <div className="space-y-2">
                          <p className="text-xs text-muted-foreground">Generated character (reused for future posts until you regenerate):</p>
                          <div className="inline-flex rounded-md border border-border bg-black/90 p-2">
                            <img src={characterPreviewUrl} alt="Generated character preview" className="h-28 w-auto object-contain" />
                          </div>
                        </div>
                      ) : (
                        <p className="text-xs text-muted-foreground">No character generated yet. Generate one, then it will be reused when a prompt mentions you or a character.</p>
                      )}
                    </div>
                  )}

                  <div className="space-y-2.5 border-t border-border/70 pt-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <p className="text-xs font-medium text-foreground">Sample 4:5 character poster</p>
                        <p className="text-xs text-muted-foreground">
                          Preview how your active mode, colors, and brand lockup render on a LinkedIn poster ($0 local render).
                        </p>
                      </div>
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        disabled={isLoadingCardPreview}
                        onClick={() => void handleLoadCardPreview()}
                      >
                        {isLoadingCardPreview ? "Rendering..." : cardPreviewUrl ? "Refresh poster preview" : "Preview sample poster"}
                      </Button>
                    </div>
                    {cardPreviewUrl && (
                      <div className="overflow-hidden rounded-lg border border-border bg-black/95 w-64 aspect-[4/5]">
                        <img
                          src={cardPreviewUrl}
                          alt="Sample 4:5 character poster preview"
                          width={256}
                          height={320}
                          className="h-full w-full object-cover"
                        />
                      </div>
                    )}
                  </div>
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

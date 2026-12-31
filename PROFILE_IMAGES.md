# Profile photos and partner school logos

- Optional learner registration photos; the same controls are available in admin-created staff accounts and partner invitation acceptance.
- Phone camera option and ordinary file picker. Existing accounts can upload, replace and remove their own photo in My profile photo, including restricted pending admissions.
- Only the signed-in account holder can retrieve their photo. No learner or teacher photo is made public. Minor photo uploads require guardian permission.
- Partner school applications can include an official badge. Approved school members see that school's badge in the portal; the coordinator and AGEB administrator can replace/remove it. Pending school badges are accessible only to AGEB administration. Public logo use follows the existing Stage 24 publish/review workflow, and replacement of a published logo returns the profile to review.
- Raster files are decoded, resized, stripped of metadata, re-encoded as WebP, limited to 64 KB per stored image, and persisted in the existing database. 6 MB raw input / 20 megapixel limit. 48 MiB total image storage allowance; removal remains available. No paid storage or external services.
- The only new table is account_profile_photo. Existing stage24_school_profile.logo is reused. No existing records are removed by migration. Learner deletion removes the corresponding photo.
- Teacher account creation and partner approval/role boundaries are unchanged. The Android launch app opens the existing secure browser portal; camera support depends on the device/browser.

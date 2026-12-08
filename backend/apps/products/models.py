"""
Product models for Junkbin.io

Models for documenting consumer electronics products and their images.
"""
import uuid
from django.db import models
from django.conf import settings
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVector, SearchVectorField
from django.core.validators import FileExtensionValidator
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _
from imagekit.models import ImageSpecField
from imagekit.processors import ResizeToFill, ResizeToFit
from PIL import Image


class AlphaToBlack:
    """ImageKit processor that composites transparent images onto a black background."""

    def process(self, image):
        if image.mode in ('RGBA', 'P', 'LA'):
            if image.mode == 'P':
                image = image.convert('RGBA')
            background = Image.new('RGB', image.size, (0, 0, 0))
            background.paste(image, mask=image.split()[-1])
            return background
        return image


def image_has_transparency(image):
    """True if `image` (a PIL Image) has a genuinely transparent background -
    not just an incidental alpha channel that happens to be fully opaque
    everywhere. Used to auto-exclude already-transparent uploads from the
    background-removal moderator tooling, since removing "the background"
    from an image that doesn't have one doesn't mean anything."""
    if image.mode == 'P':
        return 'transparency' in image.info
    if image.mode in ('RGBA', 'LA'):
        alpha_min, _alpha_max = image.getchannel('A').getextrema()
        return alpha_min < 250
    return False


class AdaptiveThumbnail:
    """
    ImageKit processor for product thumbnails.

    Hard-crops to fill the target box when the source is reasonably close to
    the target aspect ratio, which looks natural. Photos with a much
    different aspect ratio (tall portrait shots, wide panorama/box scans,
    etc.) would have a hard crop zoom in on a thin sliver of the subject, so
    those are letterboxed onto a padded canvas instead, keeping the whole
    photo visible.
    """

    def __init__(self, width, height, max_ratio_deviation=0.2, pad_color=(10, 10, 15)):
        # 0.2 keeps common photography ratios (3:2, 5:4) hard-cropped, but pushes
        # square (1:1) images into letterbox — 1:1 vs. this class's 480x360 (4:3)
        # target deviates ~0.25, which used to sit just under a 0.3 threshold and
        # still got hard-cropped, clipping the subject on square vendor/stock photos.
        self.width = width
        self.height = height
        self.max_ratio_deviation = max_ratio_deviation
        self.pad_color = pad_color

    def process(self, image):
        target_ratio = self.width / self.height
        src_ratio = image.width / image.height
        deviation = abs(src_ratio - target_ratio) / target_ratio

        if deviation <= self.max_ratio_deviation:
            return ResizeToFill(self.width, self.height).process(image)

        fitted = ResizeToFit(self.width, self.height).process(image)
        canvas = Image.new('RGB', (self.width, self.height), self.pad_color)
        offset = ((self.width - fitted.width) // 2, (self.height - fitted.height) // 2)
        canvas.paste(fitted, offset)
        return canvas


# Allowed file extensions for uploads
ALLOWED_SCHEMATIC_EXTENSIONS = [
    # SVG is intentionally excluded: it's an XML/script-capable format and
    # nginx serves /media/ files directly with no sanitization or CSP, so an
    # uploaded SVG could carry a stored-XSS payload that runs in-origin for
    # anyone (notably moderators) who opens it. PDF/PNG/etc. cover the need.
    'pdf', 'png', 'jpg', 'jpeg', 'jfif', 'gif', 'webp', 'zip',
    # Altium Designer (OLE compound file format)
    'schdoc', 'pcbdoc', 'prjpcb',
    # KiCad >=6 (S-expression text format)
    'kicad_sch', 'kicad_pcb', 'kicad_pro',
    # STEP 3D models (ISO-10303-21 text format)
    'step', 'stp',
    # Legacy/tool-varying EDA text formats (KiCad <6, Eagle, gEDA)
    'sch', 'brd', 'dxf', 'gbr',
    # Repair-community board-view formats (OpenBoardview-compatible):
    # .pcb (XZZPCB), .tvw (Teboview, proprietary/undocumented), .fz
    # (encrypted board-view export)
    'pcb', 'tvw', 'fz',
]
ALLOWED_IMAGE_EXTENSIONS = ['png', 'jpg', 'jpeg', 'jfif', 'gif', 'webp', 'avif']
ALLOWED_FIRMWARE_EXTENSIONS = ['bin', 'hex', 'rom', 'img', 'dump', 'fw', 'elf', 'zip', 'fd', 'cap', 'wph', 'fl1', 'fl2', 'bio', 'eep']


def product_image_path(instance, filename):
    """Generate upload path for product images."""
    ext = filename.split('.')[-1]
    new_filename = f'{uuid.uuid4().hex}.{ext}'
    return f'products/{instance.product.id}/{new_filename}'


class Product(models.Model):
    """
    Represents a consumer electronics product with teardown documentation.
    """

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False
    )

    # Basic identification
    manufacturer = models.CharField(
        max_length=200,
        db_index=True,
        help_text=_('Product manufacturer (e.g., Samsung, Sony)')
    )
    model_number = models.CharField(
        max_length=200,
        db_index=True,
        help_text=_('Model number or name')
    )
    revision = models.CharField(
        max_length=50,
        blank=True,
        help_text=_('Hardware revision if applicable')
    )
    region = models.CharField(
        max_length=20,
        choices=settings.REGIONS,
        default='global',
        help_text=_('Region variant')
    )

    # Classification
    category = models.CharField(
        max_length=50,
        choices=settings.PRODUCT_CATEGORIES,
        db_index=True,
        help_text=_('Product category')
    )
    subcategory = models.CharField(
        max_length=100,
        blank=True,
        help_text=_('Optional subcategory')
    )

    # Additional info
    year_manufactured = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text=_('Manufacturing year')
    )
    fcc_id = models.CharField(
        max_length=50,
        blank=True,
        db_index=True,
        help_text=_('FCC ID for US devices')
    )
    ic_id = models.CharField(
        max_length=50,
        blank=True,
        help_text=_('IC ID for Canadian devices')
    )
    part_number = models.CharField(
        max_length=100,
        blank=True,
        help_text=_('Manufacturer part number')
    )

    # Description
    description = models.TextField(
        blank=True,
        help_text=_('Product description and notes')
    )
    teardown_notes = models.TextField(
        blank=True,
        help_text=_('Notes about the teardown process')
    )
    source_url = models.URLField(
        max_length=500,
        blank=True,
        help_text=_('External source (e.g. wiki page) this documentation was derived from')
    )

    # URL slug for SEO-friendly URLs
    slug = models.SlugField(
        max_length=300,
        unique=True,
        blank=True
    )

    # Metadata
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='created_products'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Moderation status
    is_approved = models.BooleanField(
        default=False,
        help_text=_('Whether product has been approved by moderator')
    )
    is_featured = models.BooleanField(
        default=False,
        help_text=_('Featured on homepage')
    )

    # Statistics (denormalized for performance)
    import_source = models.CharField(
        max_length=120, blank=True, db_index=True,
        help_text=_('Bulk-import batch tag (e.g. norway-bom:Asus_P4SD-VX_R2.01); never shown on the site')
    )
    category_locked = models.BooleanField(
        default=False,
        help_text=_('A moderator set the category; bulk imports leave category and subcategory alone')
    )
    bom_bonus_tier = models.PositiveSmallIntegerField(
        default=0,
        help_text=_('Highest BOM-size bonus tier already paid to the creator (0, 10, 25 or 50 components)')
    )
    component_count = models.PositiveIntegerField(
        default=0,
        help_text=_('Number of documented components')
    )
    view_count = models.PositiveIntegerField(
        default=0,
        help_text=_('Number of times viewed')
    )

    # Full-text search vector (auto-updated on save)
    search_vector = SearchVectorField(null=True, editable=False)

    class Meta:
        verbose_name = _('product')
        verbose_name_plural = _('products')
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['manufacturer', 'model_number']),
            models.Index(fields=['category', '-created_at']),
            models.Index(fields=['is_approved', '-created_at']),
            GinIndex(fields=['search_vector']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['manufacturer', 'model_number', 'revision', 'region'],
                name='unique_product_variant'
            )
        ]

    def __str__(self):
        parts = [self.manufacturer, self.model_number]
        if self.revision:
            parts.append(f'Rev {self.revision}')
        if self.region != 'global':
            parts.append(f'({self.region.upper()})')
        return ' '.join(parts)

    def save(self, *args, **kwargs):
        if not self.slug:
            base_slug = slugify(f'{self.manufacturer}-{self.model_number}')
            if self.revision:
                base_slug = f'{base_slug}-{slugify(self.revision)}'
            if self.region != 'global':
                base_slug = f'{base_slug}-{self.region}'

            # Ensure uniqueness
            slug = base_slug
            counter = 1
            while Product.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug = f'{base_slug}-{counter}'
                counter += 1
            self.slug = slug

        super().save(*args, **kwargs)

        # Update search vector after save (uses SQL so needs pk) - but only
        # when a field it's actually built from changed. Moderation actions
        # like approve/reject call save(update_fields=['is_approved']) on
        # every hot path, and recomputing a 5-field to_tsvector from scratch
        # on every one of those was pure waste.
        update_fields = kwargs.get('update_fields')
        search_fields = {'manufacturer', 'model_number', 'fcc_id', 'description', 'teardown_notes'}
        if update_fields is None or search_fields & set(update_fields):
            Product.objects.filter(pk=self.pk).update(
                search_vector=(
                    SearchVector('manufacturer', weight='A') +
                    SearchVector('model_number', weight='A') +
                    SearchVector('fcc_id', weight='B') +
                    SearchVector('description', weight='C') +
                    SearchVector('teardown_notes', weight='D')
                )
            )

    @property
    def primary_image(self):
        """Return the admin-chosen preview image, else an overview image, else any."""
        return (
            self.images.filter(is_primary=True).first()
            or self.images.filter(image_type='overview').first()
            or self.images.first()
        )

    def increment_view_count(self):
        """Increment view count (use F() to avoid race conditions)."""
        from django.db.models import F
        Product.objects.filter(pk=self.pk).update(view_count=F('view_count') + 1)

    def update_component_count(self):
        """Update denormalized component count."""
        self.component_count = self.product_components.count()
        self.save(update_fields=['component_count'])


class ProductImage(models.Model):
    """
    Images associated with a product (PCB photos, overviews, etc.)
    """

    class ImageType(models.TextChoices):
        OVERVIEW = 'overview', _('Overview/Box')
        PCB_TOP = 'pcb_top', _('PCB Top Side')
        PCB_BOTTOM = 'pcb_bottom', _('PCB Bottom Side')
        CLOSEUP = 'closeup', _('Close-up Detail')
        LABEL = 'label', _('Label/Sticker')
        INTERNAL = 'internal', _('Internal View')
        PORTS = 'ports', _('Ports/Connectors')
        DAMAGE = 'damage', _('Damage/Issue')
        SCHEMATIC = 'schematic', _('Schematic')
        OTHER = 'other', _('Other')

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name='images'
    )

    # Image file
    image = models.ImageField(
        upload_to=product_image_path,
        help_text=_('High-resolution product image'),
        validators=[FileExtensionValidator(allowed_extensions=ALLOWED_IMAGE_EXTENSIONS)]
    )

    # Generated thumbnails
    thumbnail = ImageSpecField(
        source='image',
        processors=[AlphaToBlack(), AdaptiveThumbnail(480, 360)],
        format='JPEG',
        options={'quality': 85}
    )
    medium = ImageSpecField(
        source='image',
        processors=[AlphaToBlack(), ResizeToFit(800, 800)],
        format='JPEG',
        options={'quality': 90}
    )

    # Metadata
    image_type = models.CharField(
        max_length=20,
        choices=ImageType.choices,
        default=ImageType.OVERVIEW
    )
    caption = models.CharField(
        max_length=500,
        blank=True,
        help_text=_('Image caption or description')
    )
    display_order = models.PositiveSmallIntegerField(
        default=0,
        help_text=_('Order in image gallery')
    )
    is_primary = models.BooleanField(
        default=False,
        help_text=_('Use this image as the product preview. Only one image per '
                    'product can be primary; setting it here clears the others.')
    )

    # Upload info
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='uploaded_images'
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)

    # Image dimensions (auto-populated)
    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)
    file_size = models.PositiveIntegerField(null=True, blank=True)

    # Source attribution (images found online rather than uploaded by a member)
    source_url = models.URLField(
        max_length=1000,
        blank=True,
        help_text=_('Page this image was found on')
    )
    source_notes = models.TextField(
        blank=True,
        help_text=_('Attribution and source information')
    )

    # Moderation
    is_approved = models.BooleanField(
        default=False,
        help_text=_('Whether image has been approved by moderator')
    )

    # Background removal (apps.media_tools)
    background_removed = models.BooleanField(
        default=False,
        help_text=_('Whether this image has had its background auto-removed')
    )
    has_transparency = models.BooleanField(
        default=False,
        help_text=_('Whether this image already has a transparent background')
    )

    class Meta:
        verbose_name = _('product image')
        verbose_name_plural = _('product images')
        ordering = ['display_order', 'uploaded_at']
        indexes = [
            models.Index(fields=['is_approved', '-uploaded_at']),
        ]
        constraints = [
            # A product can nominate at most one preview image. Enforced in the
            # database as well as in save(), so a bulk update or a raw import
            # can't leave two images both claiming to be the preview.
            models.UniqueConstraint(
                fields=['product'],
                condition=models.Q(is_primary=True),
                name='unique_primary_image_per_product',
            ),
        ]

    def __str__(self):
        return f'{self.product} - {self.get_image_type_display()}'

    def make_primary(self):
        """Promote this image to be the product's preview image."""
        self.is_primary = True
        self.save(update_fields=['is_primary'])

    def save(self, *args, **kwargs):
        # Auto-populate image dimensions
        if self.image and not self.width:
            try:
                self.width = self.image.width
                self.height = self.image.height
                self.file_size = self.image.size
                with Image.open(self.image) as img:
                    self.has_transparency = image_has_transparency(img)
            except Exception:
                pass
        # Only one image per product may be the preview, so stand down any
        # sibling first - otherwise the partial unique constraint rejects
        # this write.
        if self.is_primary:
            ProductImage.objects.filter(
                product_id=self.product_id, is_primary=True
            ).exclude(pk=self.pk).update(is_primary=False)
        super().save(*args, **kwargs)


def schematic_file_path(instance, filename):
    """Generate upload path for schematic files: under the product, or under library/<brand> for a document
    that belongs to a brand's library rather than to one product."""
    ext = filename.split('.')[-1]
    new_filename = f'{uuid.uuid4().hex}.{ext}'
    if instance.product_id:
        return f'schematics/{instance.product_id}/{new_filename}'
    return f'schematics/library/{slugify(instance.brand) or "unknown"}/{new_filename}'


def alternate_image_path(instance, filename):
    """Runner-up search photos, kept out of sight next to the product's images."""
    ext = filename.split('.')[-1]
    return f'products/{instance.product_id}/alternates/{uuid.uuid4().hex}.{ext}'


class ProductImageAlternate(models.Model):
    """
    A runner-up photo an image search found for a product, held back unseen. When a moderator
    rejects the search's photo as the wrong picture (different product, a part, blurry...), the
    best remaining alternate becomes the product's new pending photo automatically
    (promote_alternate), so a rejection doesn't simply leave the product without a photo.
    """
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='image_alternates')
    image = models.ImageField(upload_to=alternate_image_path, help_text=_('Background-removed photo'))
    original = models.ImageField(upload_to=alternate_image_path, null=True, blank=True,
                                 help_text=_('The photo as downloaded, before background removal'))
    batch = models.CharField(max_length=50)
    md5 = models.CharField(max_length=32)
    rank = models.PositiveSmallIntegerField(default=1, help_text=_('1 = next in line'))
    source_url = models.URLField(max_length=1000, blank=True)
    image_url = models.CharField(max_length=1000, blank=True)
    site = models.CharField(max_length=200, blank=True)
    title = models.CharField(max_length=300, blank=True)
    match = models.CharField(max_length=20, blank=True, help_text=_("'family': a photo of the series"))
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['product', 'rank']

    def __str__(self):
        return f'alternate {self.rank} for {self.product}'


class ImageRejection(models.Model):
    """
    Why a moderator rejected a product photo, kept after the photo itself is deleted. The photo
    search learns from it (a rejected picture is never imported again; sites whose pictures keep
    being rejected are skipped; 'Poor BG removal' cases are the test set for the cut-out), and the
    nightly dev copy of prod brings these rows to where the search runs.
    """
    product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='image_rejections')
    batch = models.CharField(max_length=50, blank=True, help_text=_('Import batch, if imported'))
    md5 = models.CharField(max_length=32, blank=True)
    site = models.CharField(max_length=200, blank=True)
    source_url = models.URLField(max_length=1000, blank=True)
    image_url = models.CharField(max_length=1000, blank=True)
    reason = models.CharField(max_length=50, blank=True, help_text=_('The preset the moderator picked'))
    notes = models.TextField(blank=True)
    background_removed = models.BooleanField(default=False)
    alternate_promoted = models.BooleanField(default=False)
    rejected_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                    blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.reason or "rejected"}: {self.site or self.source_url}'


class Schematic(models.Model):
    """
    Schematics and service documentation for products.

    Supports PDFs, images, and other technical documentation that aids
    in the Right to Repair movement.
    """

    class SchematicType(models.TextChoices):
        FULL_SCHEMATIC = 'full_schematic', _('Full Schematic')
        BLOCK_DIAGRAM = 'block_diagram', _('Block Diagram')
        PCB_LAYOUT = 'pcb_layout', _('PCB Layout')
        SERVICE_MANUAL = 'service_manual', _('Service Manual')
        USER_MANUAL = 'user_manual', _('User Manual')
        DATASHEET = 'datasheet', _('Component Datasheet')
        PINOUT = 'pinout', _('Pinout Diagram')
        WIRING_DIAGRAM = 'wiring_diagram', _('Wiring Diagram')
        BOM = 'bom', _('Bill of Materials')
        OTHER = 'other', _('Other Documentation')

    # Schematic types worth running text/table BOM extraction on - i.e. ones
    # that plausibly contain an actual parts list. Circuit diagrams (full
    # schematic, block diagram, PCB layout, wiring diagram) don't have BOM
    # tables to find; their components are drawn symbols with designator
    # labels scattered spatially across the page, which needs the separate
    # OCR + spatial-matching pipeline instead of text/table extraction.
    BOM_EXTRACTABLE_TYPES = {'service_manual', 'bom'}

    class SourceType(models.TextChoices):
        OFFICIAL = 'official', _('Official/Manufacturer')
        COMMUNITY = 'community', _('Community Contributed')
        REVERSE_ENGINEERED = 'reverse_engineered', _('Reverse Engineered')
        FCC_FILING = 'fcc_filing', _('FCC Filing')
        LEAKED = 'leaked', _('Leaked Document')
        UNKNOWN = 'unknown', _('Unknown Source')

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name='schematics',
        null=True,
        blank=True,
        help_text=_("The product this document is for; empty for a document in a brand's library "
                    "(a bulletin for a whole line, a training guide)")
    )
    brand = models.CharField(
        max_length=100,
        blank=True,
        db_index=True,
        help_text=_('The maker: filled from the product when there is one, the only owner otherwise')
    )

    # File
    file = models.FileField(
        upload_to=schematic_file_path,
        help_text=_('Schematic file (PDF, PNG, JPG, etc.)'),
        validators=[FileExtensionValidator(allowed_extensions=ALLOWED_SCHEMATIC_EXTENSIONS)]
    )
    file_type = models.CharField(
        max_length=20,
        blank=True,
        help_text=_('File extension/type')
    )
    file_size = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text=_('File size in bytes')
    )

    # Metadata
    schematic_type = models.CharField(
        max_length=30,
        choices=SchematicType.choices,
        default=SchematicType.FULL_SCHEMATIC
    )
    title = models.CharField(
        max_length=300,
        help_text=_('Descriptive title for this schematic')
    )
    description = models.TextField(
        blank=True,
        help_text=_('Additional details about this schematic')
    )
    version = models.CharField(
        max_length=50,
        blank=True,
        help_text=_('Version or revision of the schematic')
    )
    page_count = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text=_('Number of pages (for PDFs)')
    )

    # Source attribution
    source_type = models.CharField(
        max_length=30,
        choices=SourceType.choices,
        default=SourceType.COMMUNITY
    )
    source_url = models.URLField(
        max_length=500,
        blank=True,
        help_text=_('URL where this schematic was obtained')
    )
    source_notes = models.TextField(
        blank=True,
        help_text=_('Attribution and source information')
    )

    # Right to Repair context
    repair_relevance = models.TextField(
        blank=True,
        help_text=_('How this schematic helps with repairs')
    )

    # Upload info
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='uploaded_schematics'
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Moderation
    is_approved = models.BooleanField(
        default=False,
        help_text=_('Whether schematic has been verified/approved')
    )

    # Statistics
    download_count = models.PositiveIntegerField(
        default=0,
        help_text=_('Number of times downloaded')
    )

    # BOM extraction tracking (see ComponentSuggestion / extract_bom action) -
    # null means never processed; set on every run (even zero-candidate ones)
    # so a batch sweep doesn't keep reprocessing the same document.
    bom_extracted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = _('schematic')
        verbose_name_plural = _('schematics')
        ordering = ['schematic_type', '-uploaded_at']
        indexes = [
            models.Index(fields=['product', 'schematic_type']),
            models.Index(fields=['is_approved', '-uploaded_at']),
        ]

    def __str__(self):
        return f'{self.product or self.brand} - {self.title}'

    @property
    def page_path(self):
        """Where the site shows this document: its product's page, or the library filtered to its brand."""
        if self.product_id:
            return f'/products/{self.product_id}'
        from urllib.parse import quote
        return f'/schematics?brand={quote(self.brand)}'

    def save(self, *args, **kwargs):
        # Auto-populate file info
        if self.file:
            if not self.file_type:
                self.file_type = self.file.name.split('.')[-1].lower()
            if not self.file_size:
                try:
                    self.file_size = self.file.size
                except Exception:
                    pass
        if self.product_id and not self.brand:
            self.brand = self.product.manufacturer
        super().save(*args, **kwargs)

    def increment_download_count(self):
        """Increment download count."""
        from django.db.models import F
        Schematic.objects.filter(pk=self.pk).update(
            download_count=F('download_count') + 1
        )


def firmware_file_path(instance, filename):
    """Generate upload path for firmware files."""
    ext = filename.split('.')[-1]
    new_filename = f'{uuid.uuid4().hex}.{ext}'
    return f'firmware/{instance.product.id}/{new_filename}'


class Firmware(models.Model):
    """
    Recovered/dumped firmware binaries for products.

    Preserving firmware images lets owners re-flash devices bricked by a
    failed OTA update or a swapped flash chip - part of the Right to
    Repair movement.
    """

    class SourceType(models.TextChoices):
        OFFICIAL = 'official', _('Official/Manufacturer Release')
        DUMPED = 'dumped', _('Dumped from Device')
        COMMUNITY = 'community', _('Community Contributed')
        REVERSE_ENGINEERED = 'reverse_engineered', _('Reverse Engineered')
        LEAKED = 'leaked', _('Leaked')
        UNKNOWN = 'unknown', _('Unknown Source')

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name='firmware_files'
    )

    # File
    file = models.FileField(
        upload_to=firmware_file_path,
        help_text=_('Firmware binary (BIN, HEX, ROM, IMG, etc.)'),
        validators=[FileExtensionValidator(allowed_extensions=ALLOWED_FIRMWARE_EXTENSIONS)]
    )
    file_type = models.CharField(
        max_length=20,
        blank=True,
        help_text=_('File extension/type')
    )
    file_size = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text=_('File size in bytes')
    )

    # Metadata
    title = models.CharField(
        max_length=300,
        help_text=_('Descriptive title for this firmware')
    )
    description = models.TextField(
        blank=True,
        help_text=_('Additional details about this firmware')
    )
    version = models.CharField(
        max_length=50,
        blank=True,
        help_text=_('Firmware version')
    )
    chip_architecture = models.CharField(
        max_length=100,
        blank=True,
        help_text=_('Chip or architecture this firmware targets (e.g. ESP32, ARM Cortex-M4)')
    )

    # Source attribution
    source_type = models.CharField(
        max_length=30,
        choices=SourceType.choices,
        default=SourceType.DUMPED
    )
    source_url = models.URLField(
        max_length=500,
        blank=True,
        help_text=_('URL where this firmware was obtained')
    )
    source_notes = models.TextField(
        blank=True,
        help_text=_('Attribution, extraction method, and source information')
    )

    # Upload info
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='uploaded_firmware'
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Moderation
    is_approved = models.BooleanField(
        default=False,
        help_text=_('Whether firmware has been verified/approved')
    )

    # Statistics
    download_count = models.PositiveIntegerField(
        default=0,
        help_text=_('Number of times downloaded')
    )

    class Meta:
        verbose_name = _('firmware')
        verbose_name_plural = _('firmware')
        ordering = ['-uploaded_at']
        indexes = [
            models.Index(fields=['product', '-uploaded_at']),
            models.Index(fields=['is_approved', '-uploaded_at']),
        ]

    def __str__(self):
        return f'{self.product} - {self.title}'

    def save(self, *args, **kwargs):
        # Auto-populate file info
        if self.file:
            if not self.file_type:
                self.file_type = self.file.name.split('.')[-1].lower()
            if not self.file_size:
                try:
                    self.file_size = self.file.size
                except Exception:
                    pass
        super().save(*args, **kwargs)

    def increment_download_count(self):
        """Increment download count."""
        from django.db.models import F
        Firmware.objects.filter(pk=self.pk).update(
            download_count=F('download_count') + 1
        )


def suggestion_source_path(instance, filename):
    """Generate upload path for the source document behind a component suggestion."""
    ext = filename.split('.')[-1]
    new_filename = f'{uuid.uuid4().hex}.{ext}'
    return f'component_suggestions/{instance.product.id}/{new_filename}'


class ComponentSuggestion(models.Model):
    """
    A machine-extracted candidate component, pending moderator review.

    Populated by parsing a manual/service-doc PDF, OCR-scanning a circuit
    diagram, or (in future) OCR of PCB photos. Never linked into the live
    parts list directly - a moderator must approve it, at which point a
    real Component + ProductComponent pair is created from its data.
    """

    class SourceType(models.TextChoices):
        PDF_MANUAL = 'pdf_manual', _('PDF Manual/Service Doc')
        SCHEMATIC_OCR = 'schematic_ocr', _('Schematic OCR')
        PHOTO_OCR = 'photo_ocr', _('PCB Photo OCR')

    class Confidence(models.TextChoices):
        HIGH = 'high', _('High (table extraction)')
        MEDIUM = 'medium', _('Medium')
        LOW = 'low', _('Low (heuristic text match)')

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name='component_suggestions'
    )

    # Source
    source_type = models.CharField(
        max_length=20,
        choices=SourceType.choices,
        default=SourceType.PDF_MANUAL
    )
    source_file = models.FileField(
        upload_to=suggestion_source_path,
        null=True,
        blank=True,
        help_text=_('The manual/document this was extracted from')
    )
    page_number = models.PositiveIntegerField(null=True, blank=True)
    extraction_context = models.TextField(
        blank=True,
        help_text=_('Raw extracted row/line, for moderator sanity-checking')
    )
    confidence = models.CharField(
        max_length=10,
        choices=Confidence.choices,
        default=Confidence.MEDIUM
    )

    # Extracted candidate data (mirrors ProductComponent + Component fields)
    part_number = models.CharField(max_length=200, blank=True)
    manufacturer = models.CharField(max_length=200, blank=True)
    reference_designator = models.CharField(max_length=255, blank=True)
    component_type = models.CharField(max_length=50, blank=True)
    package_type = models.CharField(max_length=50, blank=True)
    description = models.CharField(max_length=500, blank=True)
    value_raw = models.CharField(max_length=100, blank=True)
    quantity = models.PositiveSmallIntegerField(default=1)
    location_description = models.CharField(max_length=200, blank=True)

    # Best-effort match against the existing Component catalog
    matched_component = models.ForeignKey(
        'components.Component',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='+'
    )

    # Upload info
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='uploaded_component_suggestions'
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)

    # Moderation - approving converts this into a real ProductComponent and
    # deletes the suggestion; rejecting just deletes it. is_approved stays
    # False for the lifetime of every row still in the table, but is kept
    # for consistency with the moderation queue's is_approved=False pattern.
    is_approved = models.BooleanField(default=False)

    class Meta:
        verbose_name = _('component suggestion')
        verbose_name_plural = _('component suggestions')
        ordering = ['-uploaded_at']
        indexes = [
            models.Index(fields=['product', '-uploaded_at']),
            models.Index(fields=['is_approved', '-uploaded_at']),
        ]

    def __str__(self):
        return f'{self.product} - {self.part_number or self.reference_designator or "suggestion"}'


class ProductComment(models.Model):
    """
    User comments on products — repair tips, questions, notes.
    """

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name='comments'
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='product_comments'
    )
    content = models.TextField(
        max_length=2000,
        help_text=_('Comment text (max 2000 characters)')
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _('product comment')
        verbose_name_plural = _('product comments')
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['product', '-created_at']),
        ]

    def __str__(self):
        return f'Comment by {self.author} on {self.product}'


class RepairReport(models.Model):
    """
    Structured repair write-up: symptom, diagnostics, and (if found) the fix.

    Distinct from ProductComment — this is moderated, structured content
    meant to be scannable and searchable, not a free-for-all discussion.
    """

    class Status(models.TextChoices):
        UNRESOLVED = 'unresolved', _('Unresolved')
        RESOLVED = 'resolved', _('Resolved')

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name='repair_reports'
    )
    product_component = models.ForeignKey(
        'components.ProductComponent',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='repair_reports',
        help_text=_('Specific component this repair concerns, if known')
    )

    title = models.CharField(
        max_length=200,
        help_text=_('Short summary, e.g. "USB-C stuck at 5V, no negotiation"')
    )
    symptom = models.TextField(
        help_text=_('Observed behavior — what is/was wrong')
    )
    diagnostics = models.TextField(
        blank=True,
        help_text=_('Tools used and readings taken')
    )
    resolution = models.TextField(
        blank=True,
        help_text=_('What fixed it (required once marked resolved)')
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.UNRESOLVED
    )

    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='repair_reports'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    is_approved = models.BooleanField(
        default=False,
        help_text=_('Whether this repair report has been reviewed/approved')
    )

    helpful_count = models.PositiveIntegerField(default=0)
    unhelpful_count = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = _('repair report')
        verbose_name_plural = _('repair reports')
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['product', 'is_approved', '-created_at']),
            models.Index(fields=['status']),
        ]

    def __str__(self):
        return f'{self.title} ({self.product})'

    def recalculate_votes(self):
        self.helpful_count = self.votes.filter(
            vote_type=RepairReportVote.VoteType.HELPFUL
        ).count()
        self.unhelpful_count = self.votes.filter(
            vote_type=RepairReportVote.VoteType.NOT_HELPFUL
        ).count()
        self.save(update_fields=['helpful_count', 'unhelpful_count'])


class RepairReportVote(models.Model):
    """A user's helpful/not-helpful vote on a repair report. One vote per user."""

    class VoteType(models.TextChoices):
        HELPFUL = 'helpful', _('Helpful')
        NOT_HELPFUL = 'not_helpful', _('Not Helpful')

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False
    )
    repair_report = models.ForeignKey(
        RepairReport,
        on_delete=models.CASCADE,
        related_name='votes'
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='repair_report_votes'
    )
    vote_type = models.CharField(max_length=15, choices=VoteType.choices)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _('repair report vote')
        verbose_name_plural = _('repair report votes')
        constraints = [
            models.UniqueConstraint(
                fields=['repair_report', 'user'],
                name='unique_repair_vote_per_user'
            )
        ]

    def __str__(self):
        return f'{self.user} → {self.vote_type} on {self.repair_report}'


class ProductLink(models.Model):
    """One product goes into another: a mainboard or sub-board (the part) fitted in a laptop or
    other device (the host). Knowing which board sits in which machine is what lets a reader go
    from the machine on their bench to the schematic of the board inside it. Read-only on the
    site; bulk imports create links unapproved and a review batch makes them public."""

    class Kind(models.TextChoices):
        FITTED_IN = 'fitted_in', _('Fitted in')
        PART_OF = 'part_of', _('Sub-board of')          # a daughterboard (part) and the mainboard it belongs with (host)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    part = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='host_links',
                             help_text=_('The board'))
    host = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='part_links',
                             help_text=_('The device the board is fitted in'))
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.FITTED_IN)
    evidence = models.TextField(blank=True, max_length=1000,
                                help_text=_('Where the connection was read from (filename, parts listing, service manual)'))
    import_source = models.CharField(max_length=120, blank=True, db_index=True,
                                     help_text=_('Bulk-import batch tag; never shown on the site'))
    is_approved = models.BooleanField(default=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['part', 'host', 'kind'], name='unique_product_link')]
        ordering = ['host__manufacturer', 'host__model_number']

    def __str__(self):
        return f'{self.part} {self.get_kind_display().lower()} {self.host}'


class ImportRejection(models.Model):
    """
    A moderator's rejection of an imported product, document or firmware, kept after the row is deleted:
    the nightly content publish (load_content) skips the same thing coming back from dev, and the import
    lanes can read why. See apps.products.rejections for what 'the same thing' means.
    """

    class ItemType(models.TextChoices):
        PRODUCT = 'product', _('Product')
        SCHEMATIC = 'schematic', _('Document')
        FIRMWARE = 'firmware', _('Firmware')

    item_type = models.CharField(max_length=20, choices=ItemType.choices)
    object_id = models.UUIDField(db_index=True)
    key = models.CharField(max_length=300, db_index=True, help_text=_('What the row was: maker and model, or file md5 and place'))
    md5 = models.CharField(max_length=32, blank=True, db_index=True)
    title = models.CharField(max_length=300, blank=True)
    reason = models.CharField(max_length=50, blank=True, help_text=_('The preset the moderator picked'))
    notes = models.TextField(blank=True)
    rejected_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                    blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.item_type} {self.title}: {self.reason or "rejected"}'


class ImportReview(models.Model):
    """
    A person's verdict on one item of a bulk-import batch (a product or component the
    import created). A batch can be bulk-approved only once enough randomly drawn items
    have been reviewed and none is flagged.
    """

    class Verdict(models.TextChoices):
        CORRECT = 'correct', _('Correct')
        FLAGGED = 'flagged', _('Flagged')

    batch = models.CharField(max_length=40, db_index=True)
    item_type = models.CharField(max_length=20)          # product | component | datasheet | firmware
    object_id = models.UUIDField()
    verdict = models.CharField(max_length=10, choices=Verdict.choices)
    note = models.TextField(blank=True, max_length=2000)
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='+')
    reviewed_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['batch', 'item_type', 'object_id'], name='unique_import_review')]
        ordering = ['-reviewed_at']

    def __str__(self):
        return f'{self.batch} {self.item_type} {self.object_id}: {self.verdict}'

"""
Component models for Junkbin.io

Models for electronic components and their relationships to products.
"""
import uuid
from django.db import models
from django.db.models.functions import Upper
from django.conf import settings
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVector, SearchVectorField
from django.core.validators import FileExtensionValidator
from django.utils.translation import gettext_lazy as _
from imagekit.models import ImageSpecField
from imagekit.processors import ResizeToFill, ResizeToFit
from PIL import Image

from apps.products.models import AlphaToBlack, ALLOWED_IMAGE_EXTENSIONS, image_has_transparency


class Component(models.Model):
    """
    Represents an electronic component (IC, transistor, capacitor, etc.)
    """

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False
    )

    # Part identification
    part_number = models.CharField(
        max_length=200,
        db_index=True,
        help_text=_('Manufacturer part number')
    )
    manufacturer = models.CharField(
        max_length=200,
        db_index=True,
        help_text=_('Component manufacturer')
    )
    manufacturer_aliases = models.JSONField(
        default=list,
        blank=True,
        help_text=_('Alternative manufacturer names')
    )

    # Classification
    component_type = models.CharField(
        max_length=50,
        choices=settings.COMPONENT_TYPES,
        db_index=True,
        help_text=_('Type of component')
    )
    package_type = models.CharField(
        max_length=50,
        blank=True,
        help_text=_('Package type (SOT-23, SOIC-8, 0805, etc.)')
    )

    # Description and function
    description = models.TextField(
        blank=True,
        help_text=_('Component description')
    )
    typical_function = models.CharField(
        max_length=200,
        blank=True,
        help_text=_('Typical application (voltage regulator, MCU, etc.)')
    )

    # Technical specifications (stored as JSON for flexibility)
    specifications = models.JSONField(
        default=dict,
        blank=True,
        help_text=_('Technical specifications')
    )

    # External references
    datasheet_url = models.URLField(
        max_length=500,
        blank=True,
        help_text=_('Link to datasheet')
    )
    octopart_url = models.URLField(
        max_length=500,
        blank=True,
        help_text=_('Octopart listing URL')
    )

    # Cross-references (equivalent parts from other manufacturers)
    cross_references = models.ManyToManyField(
        'self',
        blank=True,
        symmetrical=True,
        help_text=_('Equivalent parts')
    )

    # Alternative part numbers for the same component
    alternative_part_numbers = models.JSONField(
        default=list,
        blank=True,
        help_text=_('Alternative part numbers for this component')
    )

    # Metadata
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='created_components'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Moderation
    is_verified = models.BooleanField(
        default=False,
        help_text=_('Component information has been verified')
    )

    # Statistics
    usage_count = models.PositiveIntegerField(
        default=0,
        help_text=_('Number of products containing this component')
    )

    # Full-text search vector (auto-updated on save)
    search_vector = SearchVectorField(null=True, editable=False)

    class Meta:
        verbose_name = _('component')
        verbose_name_plural = _('components')
        ordering = ['manufacturer', 'part_number']
        indexes = [
            models.Index(fields=['part_number']),
            models.Index(fields=['manufacturer', 'part_number']),
            # iexact lookups (importers, external add): UPPER(manufacturer), UPPER(part_number)
            models.Index(Upper('manufacturer'), Upper('part_number'), name='component_upper_maker_pn_idx'),
            models.Index(fields=['component_type', '-usage_count']),
            GinIndex(fields=['search_vector']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['manufacturer', 'part_number'],
                name='unique_component'
            )
        ]

    def __str__(self):
        return f'{self.manufacturer} {self.part_number}'

    @staticmethod
    def search_vector_expression():
        return (
            SearchVector('part_number', weight='A') +
            SearchVector('manufacturer', weight='A') +
            SearchVector('typical_function', weight='B') +
            SearchVector('description', weight='C')
        )

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        # Update search vector after save (uses SQL so needs pk)
        Component.objects.filter(pk=self.pk).update(search_vector=self.search_vector_expression())

    @property
    def primary_value(self):
        """Extract the main characteristic from specifications based on component type."""
        specs = self.specifications or {}
        if not specs:
            return ''

        # Map component types to their primary spec key and unit
        extraction_rules = {
            'resistor':   [('resistance_ohm', self._format_ohms)],
            'capacitor':  [('capacitance_nf', self._format_farads_from_nf),
                           ('capacitance_pf', self._format_farads_from_pf),
                           ('capacitance_uf', self._format_farads_from_uf)],
            'inductor':   [('inductance_uh', self._format_henries_from_uh),
                           ('inductance_nh', self._format_henries_from_nh),
                           ('impedance_ohm', lambda v: f'{v:g} \u03A9')],     # common-mode chokes
            'thermistor': [('resistance_ohm', self._format_ohms)],
            'ferrite':    [('impedance_ohm', lambda v: f'{v:g} \u03A9 @ {specs["frequency_mhz"]:g} MHz'
                            if isinstance(specs.get('frequency_mhz'), (int, float)) else f'{v:g} \u03A9')],
            'crystal':    [('frequency_mhz', lambda v: self._format_freq(v))],
            'ic':         [('frequency_ghz', lambda v: f'{v} GHz'),
                           ('frequency_mhz', lambda v: self._format_freq(v)),
                           ('speed_mbps', lambda v: f'{v} Mbps'),
                           ('capacity_gb', lambda v: f'{v} GB'),
                           ('capacity_tb', lambda v: f'{v} TB'),
                           ('channels', lambda v: f'{v}-ch'),
                           ('charge_current_a', lambda v: f'{v} A'),
                           ('cores', lambda v: f'{v}-core')],
            'mcu':        [('frequency_mhz', lambda v: f'{v} MHz'),
                           ('flash_kb', lambda v: f'{v} KB flash')],
            'regulator':  [('iout_a', lambda v: f'{v} A'),
                           ('output_a', lambda v: f'{v} A')],
            'rf_module':  [('frequency_ghz', lambda v: f'{v} GHz'),
                           ('pout_dbm', lambda v: f'{v} dBm')],
            'sensor':     [('axes', lambda v: f'{v}-axis IMU'),
                           ('frequency_khz', lambda v: f'{v} kHz')],
            'connector':  [('pins', lambda v: f'{v}-pin'),
                           ('standard', lambda v: str(v))],
            'led':        [('wavelength_nm', lambda v: f'{v} nm'),
                           ('color', lambda v: str(v))],
            'diode':      [('vf_v', lambda v: f'{v} V'),
                           ('current_a', lambda v: f'{v} A')],
            'mosfet':     [('vds_v', lambda v: f'{v} V'),
                           ('rds_mohm', lambda v: f'{v} m\u03A9')],
            'transistor': [('hfe', lambda v: f'hFE {v}'),
                           ('vce_v', lambda v: f'{v} V')],
            'battery':    [('capacity_mah', lambda v: f'{v} mAh'),
                           ('voltage_v', lambda v: f'{v} V')],
            'fuse':       [('current_a', lambda v: f'{v} A'),
                           ('voltage_v', lambda v: f'{v} V')],
            'display':    [('resolution', lambda v: str(v)),
                           ('size_in', lambda v: f'{v}"')],
            'other':      [('frequency_ghz', lambda v: f'{v} GHz'),
                           ('frequency_mhz', lambda v: self._format_freq(v))],
        }

        rules = extraction_rules.get(self.component_type, [])
        for key, formatter in rules:
            val = specs.get(key)
            if val is not None:
                return formatter(val)

        return ''

    # rating columns, in display order: (name, specification keys, formatter)
    RATING_KEYS = (
        ('voltage', ('voltage_v', 'vds_v', 'vce_v')),
        ('power', ('power_w',)),
        ('current', ('current_a', 'iout_a', 'output_a', 'charge_current_a', 'irated_a')),
        ('tolerance', ('tolerance', 'tolerance_pct', 'tolerance_ppm')),
        ('dielectric', ('dielectric',)),
    )
    COMMON_WATTS = {1 / 20: '1/20', 1 / 16: '1/16', 1 / 10: '1/10', 1 / 8: '1/8', 1 / 4: '1/4', 1 / 2: '1/2',
                    3 / 4: '3/4'}

    @property
    def ratings(self):
        """Display-ready ratings for BOM columns and the specifications table:
        {name: {'text': '50 V', 'sort': 50.0}}; only what the component has.
        'sort' is the number in base units (ohm, farad, henry, hertz, volt, watt, amp)."""
        specs = self.specifications or {}
        out = {}
        value = self.primary_value
        if value:
            out['value'] = {'text': value, 'sort': self._value_si(specs)}
        for name, keys in self.RATING_KEYS:
            key = next((k for k in keys if specs.get(k) not in (None, '')), None)
            if key is None:
                continue
            v = specs[key]
            if name == 'tolerance':
                text = (f'±{v:g}%' if key == 'tolerance_pct' and isinstance(v, (int, float))
                        else f'±{v:g} ppm' if key == 'tolerance_ppm' and isinstance(v, (int, float))
                        else (str(v) if str(v)[:1] in '±+' else f'±{v}'))
                out[name] = {'text': text, 'sort': self._tolerance_si(text)}
            elif name == 'dielectric':
                out[name] = {'text': str(v), 'sort': None}
            elif isinstance(v, (int, float)):
                out[name] = {'text': self._format_rating(name, abs(v)), 'sort': float(abs(v))}
        if specs.get('load_pf') is not None:
            out['load'] = {'text': f"{specs['load_pf']:g} pF", 'sort': float(specs['load_pf'])}
        if specs.get('configuration'):
            size = specs.get('size_on_bom')
            out['configuration'] = {'text': specs['configuration'] + (f' ({size})' if size else ''), 'sort': None}
        return out

    # passive kinds whose description the BOM-line parser reads
    PARSED_TYPES = ('resistor', 'capacitor', 'inductor', 'ferrite', 'crystal', 'fuse', 'thermistor')

    def description_disagreements(self):
        """Ratings the description states differently, as the description gives them:
        {'current': '400 mA'}. A factory BOM line can say 1UH/400mA where the maker's
        datasheet (or the part number) rates the part at 0.6 A - the stored rating is the
        maker's; the description keeps the factory's words."""
        if self.component_type not in self.PARSED_TYPES or not self.description:
            return {}
        from apps.components.spec_parse import conflicts, parse_description
        _, said, _ = parse_description(self.description, self.component_type)
        stored = self.specifications or {}
        differ = set(conflicts(said, stored))
        if not differ:
            return {}
        line = Component(component_type=self.component_type, specifications=said)
        shown, out = line.ratings, {}
        value_keys = ('resistance_ohm', 'capacitance_pf', 'inductance_uh', 'impedance_ohm', 'frequency_mhz')
        if differ & set(value_keys) and 'value' in shown:
            out['value'] = shown['value']['text']
        for name, keys in self.RATING_KEYS:
            if differ & set(keys) and name in shown:
                out[name] = shown[name]['text']
        return out

    @classmethod
    def _format_rating(cls, name, v):
        if name == 'voltage':
            return f'{v / 1000:g} kV' if v >= 1000 else f'{v:g} V'
        if name == 'current':
            return f'{v * 1000:g} mA' if v < 1 else f'{v:g} A'
        if name == 'power':
            frac = next((f for w, f in cls.COMMON_WATTS.items() if abs(w - v) < 1e-9), None)
            return f'{frac} W' if frac else (f'{v * 1000:g} mW' if v < 0.05 else f'{v:g} W')
        return f'{v:g}'

    @staticmethod
    def _tolerance_si(text):
        import re
        m = re.search(r'(\d+(?:\.\d+)?)', text or '')
        return float(m.group(1)) if m and '%' in text and '+80' not in text else None

    @staticmethod
    def _value_si(specs):
        """The main value in base units, for sorting."""
        scale = {'resistance_ohm': 1, 'capacitance_pf': 1e-12, 'capacitance_nf': 1e-9, 'capacitance_uf': 1e-6,
                 'inductance_uh': 1e-6, 'inductance_nh': 1e-9, 'impedance_ohm': 1, 'frequency_mhz': 1e6,
                 'frequency_ghz': 1e9, 'frequency_khz': 1e3}
        for key, mult in scale.items():
            v = specs.get(key)
            if isinstance(v, (int, float)):
                return float(v) * mult
        return None

    @staticmethod
    def _format_ohms(val):
        if val >= 1_000_000:
            return f'{val / 1_000_000:g} M\u03A9'
        if val >= 1_000:
            return f'{val / 1_000:g} k\u03A9'
        return f'{val:g} \u03A9'

    @staticmethod
    def _format_farads_from_nf(val):
        if val >= 1_000:
            return f'{val / 1_000:g} \u00B5F'
        if val < 1:
            return f'{val * 1_000:g} pF'
        return f'{val:g} nF'

    @staticmethod
    def _format_farads_from_pf(val):
        if val >= 1_000_000:
            return f'{val / 1_000_000:g} \u00B5F'
        if val >= 1_000:
            return f'{val / 1_000:g} nF'
        return f'{val:g} pF'

    @staticmethod
    def _format_farads_from_uf(val):
        if val >= 1_000:
            return f'{val / 1_000:g} mF'
        return f'{val:g} \u00B5F'

    @staticmethod
    def _format_henries_from_uh(val):
        if val >= 1_000:
            return f'{val / 1_000:g} mH'
        if 0 < val < 0.1:                        # RF inductors read in nH: 8.2 nH, not 0.0082 uH
            return f'{round(val * 1000, 3):g} nH'
        return f'{val:g} \u00B5H'

    @staticmethod
    def _format_henries_from_nh(val):
        if val >= 1_000:
            return f'{val / 1_000:g} \u00B5H'
        return f'{val:g} nH'

    @staticmethod
    def _format_freq(val):
        if val >= 1_000:
            return f'{val / 1_000:g} GHz'
        return f'{val:g} MHz'

    def update_usage_count(self):
        """Update the denormalized usage count."""
        self.usage_count = self.product_components.count()
        self.save(update_fields=['usage_count'])


def component_image_path(instance, filename):
    """Generate upload path for component images."""
    ext = filename.split('.')[-1]
    new_filename = f'{uuid.uuid4().hex}.{ext}'
    return f'components/{instance.component.id}/{new_filename}'


class ComponentImage(models.Model):
    """Images associated with a component (photos, markings, etc.)"""

    class ImageType(models.TextChoices):
        PACKAGE = 'package', _('Package Photo')
        MARKINGS = 'markings', _('Markings/Labels')
        CLOSEUP = 'closeup', _('Close-up Detail')
        PINOUT = 'pinout', _('Pinout Reference')
        APPLICATION = 'application', _('Application/In-Circuit')
        OTHER = 'other', _('Other')

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False
    )
    component = models.ForeignKey(
        Component,
        on_delete=models.CASCADE,
        related_name='images'
    )

    image = models.ImageField(
        upload_to=component_image_path,
        help_text=_('Component image'),
        validators=[FileExtensionValidator(allowed_extensions=ALLOWED_IMAGE_EXTENSIONS)]
    )

    thumbnail = ImageSpecField(
        source='image',
        processors=[AlphaToBlack(), ResizeToFill(300, 300)],
        format='JPEG',
        options={'quality': 85}
    )
    medium = ImageSpecField(
        source='image',
        processors=[AlphaToBlack(), ResizeToFit(800, 800)],
        format='JPEG',
        options={'quality': 90}
    )

    image_type = models.CharField(
        max_length=20,
        choices=ImageType.choices,
        default=ImageType.PACKAGE
    )
    caption = models.CharField(
        max_length=500,
        blank=True,
        help_text=_('Image caption or description')
    )
    source_url = models.URLField(
        max_length=500,
        blank=True,
        help_text=_('Page the photo came from, or empty for a rendering made here')
    )
    source_notes = models.CharField(
        max_length=500,
        blank=True,
        help_text=_('Licence/author, or how a rendering was made; an imported one starts with its review batch in brackets')
    )
    display_order = models.PositiveSmallIntegerField(
        default=0,
        help_text=_('Order in image gallery')
    )

    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='uploaded_component_images'
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)

    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)
    file_size = models.PositiveIntegerField(null=True, blank=True)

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
        verbose_name = _('component image')
        verbose_name_plural = _('component images')
        ordering = ['display_order', 'uploaded_at']
        indexes = [
            models.Index(fields=['is_approved', '-uploaded_at']),
        ]

    def __str__(self):
        return f'{self.component} - {self.get_image_type_display()}'

    def save(self, *args, **kwargs):
        if self.image and not self.width:
            try:
                self.width = self.image.width
                self.height = self.image.height
                self.file_size = self.image.size
                with Image.open(self.image) as img:
                    self.has_transparency = image_has_transparency(img)
            except Exception:
                pass
        super().save(*args, **kwargs)


def type_image_path(instance, filename):
    """Generate upload path for component type default images."""
    ext = filename.split('.')[-1]
    new_filename = f'{uuid.uuid4().hex}.{ext}'
    return f'component_types/{new_filename}'


class ComponentTypeImage(models.Model):
    """
    Default images for component type + package combinations.

    When a component has no images of its own, the system falls back to the
    best-matching type image. Resolution order:
      1. Exact match on (component_type, package_type)
      2. Type-only match (package_type blank)
      3. No image
    """

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False
    )
    component_type = models.CharField(
        max_length=50,
        choices=settings.COMPONENT_TYPES,
        db_index=True,
        help_text=_('Component type this image represents')
    )
    package_type = models.CharField(
        max_length=50,
        blank=True,
        db_index=True,
        help_text=_('Package type (e.g., 0603, SOT-23). Leave blank for a type-wide default.')
    )
    image = models.ImageField(
        upload_to=type_image_path,
        help_text=_('Default image for this type/package combination'),
        validators=[FileExtensionValidator(allowed_extensions=ALLOWED_IMAGE_EXTENSIONS)]
    )
    is_approved = models.BooleanField(
        default=True,
        db_index=True,
        help_text=_('Only approved default images are shown; imported ones wait in the type-image review batch')
    )
    source_url = models.URLField(
        max_length=500,
        blank=True,
        help_text=_('Page the photo came from (for attribution and takedown)')
    )
    source_notes = models.CharField(
        max_length=500,
        blank=True,
        help_text=_('Licence and author of the photo; an imported one starts with its review batch in brackets')
    )
    thumbnail = ImageSpecField(
        source='image',
        processors=[AlphaToBlack(), ResizeToFill(300, 300)],
        format='JPEG',
        options={'quality': 85}
    )

    class Meta:
        verbose_name = _('component type image')
        verbose_name_plural = _('component type images')
        constraints = [
            models.UniqueConstraint(
                fields=['component_type', 'package_type'],
                name='unique_type_package_image'
            )
        ]
        ordering = ['component_type', 'package_type']

    def __str__(self):
        if self.package_type:
            return f'{self.get_component_type_display()} ({self.package_type})'
        return f'{self.get_component_type_display()} (default)'


def datasheet_file_path(instance, filename):
    """Generate upload path for component datasheets."""
    ext = filename.rsplit('.', 1)[-1]
    return f'datasheets/components/{instance.component.id}/{uuid.uuid4().hex}.{ext}'


ALLOWED_DATASHEET_EXTENSIONS = ['pdf', 'png', 'jpg', 'jpeg', 'jfif', 'svg']


class ComponentDatasheet(models.Model):
    """Uploaded datasheet files for a component."""

    class SourceType(models.TextChoices):
        OFFICIAL    = 'official',    _('Official Manufacturer')
        COMMUNITY   = 'community',   _('Community Upload')
        REVERSE_ENG = 'reverse_eng', _('Reverse Engineered')
        MIRROR      = 'mirror',      _('Third-party Mirror')

    component    = models.ForeignKey(Component, on_delete=models.CASCADE, related_name='datasheets')
    file         = models.FileField(
        upload_to=datasheet_file_path,
        validators=[FileExtensionValidator(allowed_extensions=ALLOWED_DATASHEET_EXTENSIONS)]
    )
    title        = models.CharField(max_length=300)
    version      = models.CharField(max_length=50, blank=True)
    source_type  = models.CharField(max_length=30, choices=SourceType.choices, default=SourceType.OFFICIAL)
    source_url   = models.URLField(max_length=500, blank=True)
    source_notes = models.TextField(blank=True)
    file_type    = models.CharField(max_length=10, blank=True)
    file_size    = models.PositiveIntegerField(null=True, blank=True)
    uploaded_by  = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='component_datasheets'
    )
    uploaded_at    = models.DateTimeField(auto_now_add=True)
    is_approved    = models.BooleanField(default=False)
    download_count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['-uploaded_at']

    def __str__(self):
        return f'{self.component} — {self.title}'

    def save(self, *args, **kwargs):
        if self.file:
            if not self.file_type:
                self.file_type = self.file.name.rsplit('.', 1)[-1].lower()
            if not self.file_size:
                try:
                    self.file_size = self.file.size
                except Exception:
                    pass
        super().save(*args, **kwargs)


class ComponentViewStats(models.Model):
    """Daily aggregate view counts for component popularity tracking."""

    component = models.ForeignKey(
        Component,
        on_delete=models.CASCADE,
        related_name='view_stats',
    )
    date = models.DateField(db_index=True)
    view_count = models.IntegerField(default=0)

    class Meta:
        verbose_name = _('component view stats')
        verbose_name_plural = _('component view stats')
        unique_together = ['component', 'date']

    def __str__(self):
        return f'{self.component} - {self.date}: {self.view_count} views'


class ProductComponent(models.Model):
    """
    Junction table linking products to components.

    Tracks where components are located on products and additional details.
    """

    class SubmissionLevel(models.TextChoices):
        BASIC = 'basic', _('Basic (Major Components)')
        ADVANCED = 'advanced', _('Advanced (Complete BOM)')

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False
    )

    product = models.ForeignKey(
        'products.Product',
        on_delete=models.CASCADE,
        related_name='product_components'
    )
    component = models.ForeignKey(
        Component,
        on_delete=models.CASCADE,
        related_name='product_components'
    )

    # Location on PCB
    reference_designator = models.TextField(
        blank=True,
        help_text=_('Reference designator(s), e.g. "U1" or "C1, C3, C8, C10"')
    )
    quantity = models.PositiveSmallIntegerField(
        default=1,
        help_text=_('Number of this component on the board')
    )
    location_description = models.CharField(
        max_length=200,
        blank=True,
        help_text=_('Description of location (near HDMI port, on power board, etc.)')
    )
    import_source = models.CharField(
        max_length=120, blank=True, db_index=True,
        help_text=_('Bulk-import batch tag; never shown on the site')
    )
    board_name = models.CharField(
        max_length=100,
        blank=True,
        help_text=_('Name of the PCB if product has multiple boards')
    )

    # Notes and additional info
    notes = models.TextField(
        blank=True,
        help_text=_('Additional notes about this component in this product')
    )

    # Reference to image showing this component
    image_reference = models.ForeignKey(
        'products.ProductImage',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        help_text=_('Image showing this component')
    )

    # Submission level
    submission_level = models.CharField(
        max_length=20,
        choices=SubmissionLevel.choices,
        default=SubmissionLevel.BASIC,
        help_text=_('Level of detail for this entry')
    )

    # Metadata
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='created_product_components'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Verification
    is_verified = models.BooleanField(
        default=False,
        help_text=_('This component mapping has been verified')
    )
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='verified_product_components'
    )
    verified_at = models.DateTimeField(null=True, blank=True)

    # Denormalized vote counts
    vote_score = models.IntegerField(
        default=0,
        help_text=_('Net weighted score (confirms - disputes)')
    )
    confirm_count = models.PositiveIntegerField(
        default=0,
        help_text=_('Number of confirm votes')
    )
    dispute_count = models.PositiveIntegerField(
        default=0,
        help_text=_('Number of dispute votes')
    )
    needs_review = models.BooleanField(
        default=False,
        help_text=_('Flagged for moderator review due to disputes')
    )

    class Meta:
        verbose_name = _('product component')
        verbose_name_plural = _('product components')
        ordering = ['reference_designator', 'component__part_number']
        indexes = [
            models.Index(fields=['product', 'component']),
            models.Index(fields=['component', 'is_verified']),
        ]

    def __str__(self):
        if self.reference_designator:
            return f'{self.product} - {self.reference_designator}: {self.component}'
        return f'{self.product} - {self.component}'

    def save(self, *args, **kwargs):
        is_new = self._state.adding
        super().save(*args, **kwargs)

        # Update denormalized counts
        if is_new:
            self.product.update_component_count()
            self.component.update_usage_count()
            # a creator growing the BOM of their approved product may reach a bonus tier
            if (self.product.is_approved and self.created_by_id and
                    self.created_by_id == self.product.created_by_id):
                from apps.users.points import award_bom_bonus
                award_bom_bonus(self.product)

    def delete(self, *args, **kwargs):
        product = self.product
        component = self.component
        super().delete(*args, **kwargs)

        # Update denormalized counts
        product.update_component_count()
        component.update_usage_count()

    def recalculate_votes(self):
        """Recalculate denormalized vote counts from the votes table."""
        from django.db.models import Sum, Count, Q

        aggregates = self.votes.aggregate(
            total_score=Sum('weight', filter=Q(vote_type='confirm'), default=0)
            - Sum('weight', filter=Q(vote_type='dispute'), default=0),
            total_confirms=Count('id', filter=Q(vote_type='confirm')),
            total_disputes=Count('id', filter=Q(vote_type='dispute')),
        )

        self.vote_score = aggregates['total_score']
        self.confirm_count = aggregates['total_confirms']
        self.dispute_count = aggregates['total_disputes']
        self.save(update_fields=['vote_score', 'confirm_count', 'dispute_count'])

        self._check_verification_threshold()
        self._check_dispute_threshold()

    def _check_verification_threshold(self):
        """Auto-verify when vote_score reaches threshold."""
        from django.conf import settings as app_settings
        from django.utils import timezone

        if self.is_verified:
            return

        if self.vote_score >= app_settings.VERIFICATION_VOTE_THRESHOLD:
            self.is_verified = True
            self.verified_by = None  # None = community-verified
            self.verified_at = timezone.now()
            self.needs_review = False
            self.save(update_fields=[
                'is_verified', 'verified_by', 'verified_at', 'needs_review'
            ])

            # Award reputation bonus to confirm voters
            bonus = app_settings.VOTE_REPUTATION_BONUS
            if bonus > 0:
                from apps.users.models import User
                confirm_user_ids = self.votes.filter(
                    vote_type='confirm'
                ).values_list('user_id', flat=True)
                User.objects.filter(id__in=confirm_user_ids).update(
                    reputation_score=models.F('reputation_score') + bonus
                )

    def _check_dispute_threshold(self):
        """Flag for review when vote_score drops below threshold."""
        from django.conf import settings as app_settings

        if self.vote_score <= app_settings.DISPUTE_REVIEW_THRESHOLD:
            if not self.needs_review:
                self.needs_review = True
                self.save(update_fields=['needs_review'])
        elif self.needs_review and self.vote_score > app_settings.DISPUTE_REVIEW_THRESHOLD:
            self.needs_review = False
            self.save(update_fields=['needs_review'])


class ComponentVote(models.Model):
    """
    A user's vote on a product-component mapping.
    One vote per user per mapping.
    """

    class VoteType(models.TextChoices):
        CONFIRM = 'confirm', _('Confirm')
        DISPUTE = 'dispute', _('Dispute')

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False
    )
    product_component = models.ForeignKey(
        ProductComponent,
        on_delete=models.CASCADE,
        related_name='votes'
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='component_votes'
    )
    vote_type = models.CharField(
        max_length=10,
        choices=VoteType.choices,
    )
    weight = models.PositiveSmallIntegerField(
        default=1,
        help_text=_('Vote weight, set at vote time based on trust status')
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _('component vote')
        verbose_name_plural = _('component votes')
        constraints = [
            models.UniqueConstraint(
                fields=['product_component', 'user'],
                name='unique_vote_per_user'
            )
        ]
        indexes = [
            models.Index(fields=['product_component', 'vote_type']),
            models.Index(fields=['user', '-created_at']),
        ]

    def __str__(self):
        return f'{self.user} → {self.vote_type} on {self.product_component}'


class Substitute(models.Model):
    """
    One part that can stand in for another, and how well. Curated (valve substitution
    tables, maker cross-reference sheets) rather than looked up, for the parts no
    distributor search can answer. Directional: `substitute` replaces `component`.
    A 7189 replaces an EL84 outright; an EL84 replaces a 7189 only where the plate
    voltage allows, so the two directions carry different grades and notes.
    """
    GRADES = [
        ('same', _('Same part under another designation')),
        ('near', _('Drop-in, with a difference to know about')),
        ('check', _('Fits the socket; check ratings or bias first')),
    ]
    GRADE_ORDER = {'same': 0, 'near': 1, 'check': 2}

    component = models.ForeignKey(Component, on_delete=models.CASCADE, related_name='substitutes')
    substitute = models.ForeignKey(Component, on_delete=models.CASCADE, related_name='substitute_for')
    grade = models.CharField(max_length=8, choices=GRADES)
    notes = models.TextField(blank=True, help_text=_('What differs and what to check, in one or two sentences'))
    source = models.CharField(max_length=200, blank=True, help_text=_('Where the equivalence comes from'))
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _('substitute')
        verbose_name_plural = _('substitutes')
        unique_together = [('component', 'substitute')]
        ordering = ['component__part_number', 'grade', 'substitute__part_number']

    def __str__(self):
        return f'{self.substitute} for {self.component} ({self.grade})'


class ExternalPartSearch(models.Model):
    """
    Cached distributor results (DigiKey/Mouser/Nexar) for a part-number search
    the site's own catalogue had no match for. Every uncached search spends
    daily API quota, so results are reused for a week across all users.
    """

    query = models.CharField(max_length=60, unique=True, help_text=_('Normalised search text'))
    results = models.JSONField(default=list, blank=True)
    sources = models.JSONField(default=list, blank=True)
    fetched_at = models.DateTimeField()
    search_count = models.PositiveIntegerField(default=1)

    class Meta:
        verbose_name = _('external part search')
        verbose_name_plural = _('external part searches')
        ordering = ['-fetched_at']

    def __str__(self):
        return f'{self.query} ({len(self.results)} results)'


class ProductRequest(models.Model):
    """
    "I need this part for <product>" - filed after a component search when the
    searcher won't create the product themselves. Lands in the moderation queue;
    a moderator creates the product (linking the component) or dismisses it.
    """

    class Status(models.TextChoices):
        PENDING = 'pending', _('Pending')
        CREATED = 'created', _('Product created')
        DISMISSED = 'dismissed', _('Dismissed')

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    component = models.ForeignKey(Component, on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='product_requests')
    manufacturer = models.CharField(max_length=200)
    model_number = models.CharField(max_length=200)
    notes = models.TextField(blank=True, max_length=2000)
    search_query = models.CharField(max_length=60, blank=True)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='product_requests')
    session_key = models.CharField(max_length=64, blank=True,
                                   help_text=_('Anonymous requester, so the request can be claimed at signup'))
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING, db_index=True)
    created_product = models.ForeignKey('products.Product', on_delete=models.SET_NULL, null=True, blank=True,
                                        related_name='+')
    handled_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    handled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = _('product request')
        verbose_name_plural = _('product requests')

    def __str__(self):
        return f'{self.manufacturer} {self.model_number} (needs {self.component})'

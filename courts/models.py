from pfc_core.media_uploads import court_complex_photo_path
from pfc_core.place_ratings import PLACE_STAR_CHOICES
from django.db import models
import zoneinfo

class Court(models.Model):
    number = models.IntegerField(unique=True)
    name = models.CharField(max_length=100, blank=True, help_text="Optional name for the court (e.g., Main Court)")
    location_description = models.TextField(blank=True, help_text="Description of the court's location")
    # picture = models.ImageField(upload_to='court_pictures/', blank=True, null=True, help_text="Optional picture of the court") # Add ImageField later if needed, requires Pillow
    is_available = models.BooleanField(default=True, help_text="If True, court is available for use. If False, court is occupied by a match")

    def __str__(self):
        return self.name if self.name else f"Court {self.number}"

    class Meta:
        ordering = ['number'] # Corrected syntax



class CourtComplex(models.Model):
    """
    A CourtComplex groups multiple courts together and provides
    facility metadata and environmental information.
    """
    name = models.CharField(max_length=200, help_text="Name of the court complex")
    description = models.TextField(help_text="Detailed description of the complex")
    
    # Court assignment - ManyToMany relationship to courts
    courts = models.ManyToManyField(
        'Court',
        blank=True,
        help_text="Courts assigned to this complex"
    )
    
    # Facility information
    distance_to_toilet = models.IntegerField(
        help_text="Distance to nearest toilet in meters", 
        null=True, blank=True
    )
    distance_to_water_hose = models.IntegerField(
        help_text="Distance to water hose in meters", 
        null=True, blank=True
    )
    has_shadow_daytime = models.BooleanField(
        default=False, null=True, blank=True,
        help_text="Whether the complex has natural shade during daytime"
    )
    has_night_lighting = models.BooleanField(
        default=False, null=True, blank=True,
        help_text="Whether the complex has lighting for night play"
    )
    public_accessibility = models.IntegerField(
        choices=[(i, f"{i} star{'s' if i != 1 else ''}") for i in range(1, 6)],
        default=3, null=True, blank=True,
        help_text="Public accessibility rating (1-5 scale)"
    )
    
    # Map and contact info
    google_maps_url = models.URLField(blank=True, help_text="Google Maps link")
    # Coordinates are stored explicitly for deterministic proximity checks.  A
    # Google Maps short URL cannot be safely or consistently parsed server-side.
    latitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Latitude of this physical court complex (decimal degrees, e.g. 37.983810)",
    )
    longitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Longitude of this physical court complex (decimal degrees, e.g. 23.727539)",
    )
    discoverable = models.BooleanField(
        default=False,
        help_text="Show this real venue in public nearby-court search (requires valid coordinates).",
    )
    operational_enabled = models.BooleanField(
        default=True, help_text="Permit PFC play and presence. External catalogue records must opt in explicitly.",
    )
    community_rewards_enabled = models.BooleanField(
        default=True, help_text="Permit venue-dependent Community Benefits, independently of discovery.",
    )
    public_hours = models.TextField(
        blank=True, 
        help_text="Public access hours (e.g., 'Mon-Fri: 09:00-22:00')"
    )
    
    # Timezone for this court complex — used for presence/attendance "now" calculations
    timezone_name = models.CharField(
        max_length=100,
        default="Europe/Athens",
        help_text="IANA timezone name for this court complex (e.g. 'Europe/Athens', 'America/New_York')"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    def __str__(self):
        return self.name
    
    def average_rating(self):
        """Calculate average user rating"""
        ratings = self.ratings.all()
        if not ratings:
            return 0
        return sum(rating.stars for rating in ratings) / len(ratings)
    
    def rating_count(self):
        """Get total number of ratings"""
        return self.ratings.count()
    
    def get_court_numbers(self):
        """Get list of court numbers assigned to this complex"""
        return list(self.courts.values_list('number', flat=True).order_by('number'))
    
    def get_court_count(self):
        """Get count of courts assigned to this complex"""
        return self.courts.count()

    def has_coordinates(self):
        """Return whether this physical complex has an explicit GPS location."""
        return self.latitude is not None and self.longitude is not None

    def allows_physical_operation(self):
        return self.operational_enabled and self.has_coordinates()

    def allows_venue_rewards(self):
        return self.operational_enabled and self.community_rewards_enabled

    def get_timezone(self):
        """Return a zoneinfo.ZoneInfo object for this complex's timezone."""
        try:
            return zoneinfo.ZoneInfo(self.timezone_name)
        except (zoneinfo.ZoneInfoNotFoundError, Exception):
            return zoneinfo.ZoneInfo("Europe/Athens")
    
    class Meta:
        ordering = ['name']
        indexes = [
            models.Index(fields=["latitude", "longitude"], name="courts_complex_geo_idx"),
            models.Index(fields=["longitude"], name="courts_complex_lon_idx"),
        ]


class CourtComplexRating(models.Model):
    """
    User ratings for court complexes with codenames for privacy
    """
    court_complex = models.ForeignKey(
        CourtComplex, 
        on_delete=models.CASCADE, 
        related_name='ratings'
    )
    codename = models.CharField(
        max_length=50, 
        help_text="User's codename for privacy"
    )
    stars = models.FloatField(
        choices=PLACE_STAR_CHOICES,
        help_text="Rating from 0.5 to 5.0 stars"
    )
    comment = models.TextField(
        blank=True, 
        help_text="Optional comment about the complex"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    
    def __str__(self):
        return f"{self.codename}: {self.stars} stars for {self.court_complex.name}"
    
    def get_player_name(self):
        """Get the actual player name from codename for display (privacy-safe)"""
        try:
            from friendly_games.models import PlayerCodename
            player_codename = PlayerCodename.objects.get(codename=self.codename)
            return player_codename.player.name
        except PlayerCodename.DoesNotExist:
            return f"Player ({self.codename})"  # Fallback if codename not found
    
    class Meta:
        ordering = ['-created_at']
        unique_together = ['court_complex', 'codename']  # One rating per codename per complex


class CourtComplexPhoto(models.Model):
    """
    Photos for court complexes (up to 4 per complex)
    """
    court_complex = models.ForeignKey(
        CourtComplex, 
        on_delete=models.CASCADE, 
        related_name='photos'
    )
    image = models.ImageField(
        upload_to=court_complex_photo_path, 
        help_text="Photo of the court complex"
    )
    caption = models.CharField(
        max_length=200, 
        blank=True, 
        help_text="Optional caption for the photo"
    )
    is_cover = models.BooleanField(
        default=False, 
        help_text="Whether this is the cover photo"
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)
    
    def __str__(self):
        return f"Photo for {self.court_complex.name}"
    
    class Meta:
        ordering = ['-is_cover', 'uploaded_at']



class CourtImportCandidate(models.Model):
    """External data stays outside all operational CourtComplex queries until reviewed."""

    source = models.CharField(max_length=100)
    external_id = models.CharField(max_length=200)
    name = models.CharField(max_length=200)
    latitude = models.DecimalField(max_digits=9, decimal_places=6)
    longitude = models.DecimalField(max_digits=9, decimal_places=6)
    timezone_name = models.CharField(max_length=100)
    attribution = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    published_complex = models.OneToOneField(
        CourtComplex, null=True, blank=True, on_delete=models.PROTECT,
        related_name="import_source",
    )
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["source", "external_id"], name="courts_import_source_unique"),
        ]

    def __str__(self):
        return f"{self.name} ({self.source}:{self.external_id})"

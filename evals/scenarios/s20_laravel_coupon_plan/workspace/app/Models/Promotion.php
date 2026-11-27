<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Builder;
use Illuminate\Database\Eloquent\Model;

/**
 * Promo otomatis (flash sale). type: 'percent' (value = persen) atau 'fixed' (value = rupiah).
 */
class Promotion extends Model
{
    protected $fillable = ['name', 'type', 'value', 'starts_at', 'ends_at'];

    protected $casts = ['starts_at' => 'datetime', 'ends_at' => 'datetime'];

    public function scopeActive(Builder $query): Builder
    {
        return $query->where('starts_at', '<=', now())->where('ends_at', '>', now());
    }
}

<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Model;

class Order extends Model
{
    protected $fillable = ['user_id', 'subtotal', 'discount_total', 'total', 'promotion_id', 'status'];

    public function items()
    {
        return $this->hasMany(OrderItem::class);
    }

    public function promotion()
    {
        return $this->belongsTo(Promotion::class);
    }
}

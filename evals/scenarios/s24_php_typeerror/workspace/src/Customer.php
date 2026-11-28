<?php
declare(strict_types=1);

final class Customer
{
    public function __construct(public readonly string $email, public readonly string $name)
    {
    }
}

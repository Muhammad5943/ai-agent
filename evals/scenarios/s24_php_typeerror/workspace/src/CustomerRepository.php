<?php
declare(strict_types=1);

final class CustomerRepository
{
    /** @var array<string, Customer> */
    private array $byEmail = [];

    public function __construct(Customer ...$customers)
    {
        foreach ($customers as $c) {
            $this->byEmail[strtolower($c->email)] = $c;
        }
    }

    public function find(string $email): ?Customer
    {
        return $this->byEmail[strtolower(trim($email))] ?? null;
    }
}

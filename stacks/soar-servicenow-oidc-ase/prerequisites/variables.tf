variable "owners" {
  description = "Object ids of other users or service principals to own the app registration, beside whoever applies this folder. A second owner means it is never left with nobody to look after it."
  type        = set(string)
  default     = []
  nullable    = false

  validation {
    condition     = alltrue([for owner in var.owners : can(regex("^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", owner))])
    error_message = "Every entry in owners must be an object id, such as 00000000-0000-0000-0000-000000000000."
  }
}

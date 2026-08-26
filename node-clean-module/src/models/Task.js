/**
 * Task model representing a task entity.
 */
class Task {
  /**
   * @param {Object} data
   * @param {string} data.id - Unique identifier for the task.
   * @param {string} data.title - Title of the task.
   * @param {string} [data.description] - Description of the task.
   * @param {boolean} [data.completed] - Completion status.
   * @param {Date} [data.createdAt] - Creation timestamp.
   */
  constructor({ id, title, description = '', completed = false, createdAt = new Date() }) {
    this.validate({ id, title, description, completed, createdAt });
    this.id = id;
    this.title = title;
    this.description = description;
    this.completed = completed;
    this.createdAt = createdAt;
  }

  /**
   * Validate task data.
   * @private
   * @throws {Error} If validation fails.
   */
  validate({ id, title, description, completed, createdAt }) {
    if (!id || typeof id !== 'string') {
      throw new Error('Task must have a non-empty string id');
    }
    if (!title || typeof title !== 'string') {
      throw new Error('Task must have a non-empty string title');
    }
    if (typeof description !== 'string') {
      throw new Error('Task description must be a string');
    }
    if (typeof completed !== 'boolean') {
      throw new Error('Task completed must be a boolean');
    }
    if (!(createdAt instanceof Date) || isNaN(createdAt.getTime())) {
      throw new Error('Task createdAt must be a valid Date object');
    }
  }

  /**
   * Convert task instance to a plain object.
   * @returns {Object}
   */
  toObject() {
    return {
      id: this.id,
      title: this.title,
      description: this.description,
      completed: this.completed,
      createdAt: this.createdAt,
    };
  }

  /**
   * Create a Task instance from a plain object.
   * @static
   * @param {Object} data - Plain object (e.g., from JSON.parse).
   * @returns {Task}
   */
  static fromObject(data) {
    // Convert createdAt string to Date if it's a string
    const { createdAt, ...rest } = data;
    const date = createdAt instanceof Date ? createdAt : new Date(createdAt);
    return new Task({ ...rest, createdAt: date });
  }
}

module.exports = Task;